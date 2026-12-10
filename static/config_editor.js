/* Configuration editor for map.json: forms generated from the server's JSON Schema (so new config fields appear by themselves),
   with dedicated handling for the parts that refer to each other (junction/road ids, exits, phases, board routes).
   Pure model helpers live in ConfigEditor.model so they can be unit-tested without a browser. */
(function (root) {
"use strict";

/* ===================================================================== model helpers (no DOM) */
const clone = o => JSON.parse(JSON.stringify(o));
const pget = (o, p) => p.reduce((a, k) => (a == null ? undefined : a[k]), o);
const pset = (o, p, v) => { let a = o; for (let i = 0; i < p.length - 1; i++) a = a[p[i]]; a[p[p.length - 1]] = v; };
const pattern = p => p.map(x => (/^\d+$/.test(String(x)) ? "*" : x)).join(".");

function node(schema, n) {                        // resolve $ref / Optional[...] / allOf wrappers
  if (!n) return {};
  if (n.$ref) return { ...node(schema, schema.$defs[n.$ref.split("/").pop()]), ...(n.description ? { description: n.description } : {}), ...("default" in n ? { default: n.default } : {}) };
  if (n.allOf && n.allOf.length === 1) { const { allOf, ...rest } = n; return { ...node(schema, allOf[0]), ...rest }; }
  if (n.anyOf) {
    const real = n.anyOf.filter(x => x.type !== "null");
    const r = node(schema, real[0] || {});
    return { ...r, nullable: n.anyOf.some(x => x.type === "null"), description: n.description || r.description, default: "default" in n ? n.default : r.default };
  }
  return n;
}

function defaults(schema, n) {
  n = node(schema, n);
  if ("default" in n && n.default !== null) return clone(n.default);
  if (n.enum) return n.enum[0];
  if (n.properties) { const o = {}; for (const [k, v] of Object.entries(n.properties)) { const d = defaults(schema, v); if (d !== undefined) o[k] = d; } return o; }
  return { array: [], string: "", integer: 0, number: 0, boolean: false, object: {} }[n.type];
}

function diff(a, b, path = []) {                  // -> [{path:[...], from, to}]
  if (JSON.stringify(a) === JSON.stringify(b)) return [];
  const isO = x => x && typeof x === "object";
  if (!isO(a) || !isO(b) || Array.isArray(a) !== Array.isArray(b)) return [{ path, from: a, to: b }];
  if (Array.isArray(a)) {
    const keyed = a.every(x => x && x.id !== undefined) && b.every(x => x && x.id !== undefined);
    if (keyed) {
      const out = [], A = Object.fromEntries(a.map(x => [x.id, x])), B = Object.fromEntries(b.map(x => [x.id, x]));
      for (const id of Object.keys(A)) out.push(...(id in B ? diff(A[id], B[id], path.concat("#" + id)) : [{ path: path.concat("#" + id), from: A[id], to: undefined }]));
      for (const id of Object.keys(B)) if (!(id in A)) out.push({ path: path.concat("#" + id), from: undefined, to: B[id] });
      return out;
    }
    if (a.length !== b.length || a.some(x => isO(x))) return [{ path, from: a, to: b }];
    return a.flatMap((x, i) => diff(x, b[i], path.concat(i)));
  }
  const out = [];
  for (const k of new Set([...Object.keys(a), ...Object.keys(b)])) out.push(...diff(a[k], b[k], path.concat(k)));
  return out;
}

const nextId = (prefix, existing) => { let n = 1; const used = new Set(existing); while (used.has(prefix + n)) n++; return prefix + n; };
const distinct = arr => arr.filter((x, i) => arr.indexOf(x) === i);

const refs = {
  renameJunction(cfg, oldId, newId) {
    let n = 0;
    for (const r of cfg.roads) { if (r.from === oldId) { r.from = newId; n++; } if (r.to === oldId) { r.to = newId; n++; } }
    for (const j of cfg.junctions) {
      if (j.approach) j.approach.upstream = (j.approach.upstream || []).map(u => (u === oldId ? (n++, newId) : u));
      for (const rt of (j.route_board && j.route_board.routes) || []) if (rt.destination === oldId) { rt.destination = newId; n++; }
    }
    return n;
  },
  renameRoad(cfg, oldId, newId) {
    let n = 0;
    for (const j of cfg.junctions) {
      for (const e of (j.approach && j.approach.exits) || []) if (e.road_id === oldId) { e.road_id = newId; n++; }
      for (const r of (j.route_board && j.route_board.routes) || []) if (r.road_id === oldId) { r.road_id = newId; n++; }
    }
    return n;
  },
  impactOfRoads(cfg, ids) {
    const s = new Set(ids); let exits = 0, routes = 0;
    for (const j of cfg.junctions) {
      exits += ((j.approach && j.approach.exits) || []).filter(e => s.has(e.road_id)).length;
      routes += ((j.route_board && j.route_board.routes) || []).filter(r => s.has(r.road_id)).length;
    }
    return { roads: [...s], exits, routes };
  },
  deleteRoads(cfg, ids) {
    const s = new Set(ids);
    cfg.roads = cfg.roads.filter(r => !s.has(r.id));
    for (const j of cfg.junctions) {
      if (j.approach) {
        const before = j.approach.exits.length;
        j.approach.exits = j.approach.exits.filter(e => !s.has(e.road_id));
        const tot = j.approach.exits.reduce((a, e) => a + e.turn_share, 0);
        if (before !== j.approach.exits.length && j.approach.exits.length) {           // keep the shares adding up to 1
          j.approach.exits.forEach(e => { e.turn_share = Math.round((tot > 0 ? e.turn_share / tot : 1 / j.approach.exits.length) * 100) / 100; });
          const off = 1 - j.approach.exits.reduce((a, e) => a + e.turn_share, 0);
          j.approach.exits[0].turn_share = Math.round((j.approach.exits[0].turn_share + off) * 100) / 100;
        }
      }
      if (j.route_board) j.route_board.routes = j.route_board.routes.filter(r => !s.has(r.road_id));
    }
  },
  impactOfJunction(cfg, id) {
    const roads = cfg.roads.filter(r => r.from === id || r.to === id).map(r => r.id);
    const i = refs.impactOfRoads(cfg, roads);
    let upstream = 0, dest = 0;
    for (const j of cfg.junctions) {
      upstream += ((j.approach && j.approach.upstream) || []).filter(u => u === id).length;
      dest += ((j.route_board && j.route_board.routes) || []).filter(r => r.destination === id).length;
    }
    return { ...i, upstream, destinations: dest };
  },
  deleteJunction(cfg, id) {
    refs.deleteRoads(cfg, cfg.roads.filter(r => r.from === id || r.to === id).map(r => r.id));
    cfg.junctions = cfg.junctions.filter(j => j.id !== id);
    for (const j of cfg.junctions) {
      if (j.approach) j.approach.upstream = j.approach.upstream.filter(u => u !== id);
      for (const r of (j.route_board && j.route_board.routes) || []) if (r.destination === id) r.destination = "";
    }
  },
};

const FALLBACK_REAL = {
  virtual: false, source: { type: "sim" }, roi: { polygon: [[470, 100], [810, 100], [810, 640], [470, 640]], coordinate_space: [1280, 720] },
  stop_line: { p1: [470, 560], p2: [810, 560] },
  approach: { id: "MAIN", name: "Main road (incoming)", exits: [], upstream: [] },
  signal: { main_group: "MAIN", conflicts: [["MAIN", "CROSS"]], phases: [
    { id: "P1", name: "MAIN_GREEN", groups_green: ["MAIN"], green_min: 10, green_max: 45, default_green: 20, yellow: 4, all_red: 2, adaptive: true },
    { id: "P2", name: "CROSS_GREEN", groups_green: ["CROSS"], green_min: 8, green_max: 25, default_green: 15, yellow: 4, all_red: 2, adaptive: true }] },
  controller: { device_id: "", protocol: "sim" }, route_board: { id: "", language: "en", panels_cols: 4, panels_rows: 4, routes: [] },
};

function newJunction(cfg, kind) {
  const id = nextId("J", cfg.junctions.map(j => j.id));
  const lat = cfg.junctions.length ? cfg.junctions.reduce((a, j) => a + j.lat, 0) / cfg.junctions.length : 12.97;
  const lon = cfg.junctions.length ? cfg.junctions.reduce((a, j) => a + j.lon, 0) / cfg.junctions.length : 77.59;
  const base = { id, name: "Junction " + id.slice(1), lat: +(lat + 0.004 * (cfg.junctions.length % 5 - 2)).toFixed(5), lon: +(lon + 0.004 * (cfg.junctions.length % 3 - 1)).toFixed(5) };
  if (kind === "virtual") return { ...base, virtual: true };
  const tpl = clone(cfg.junctions.find(j => !j.virtual) || FALLBACK_REAL);
  const old = tpl.id || "";
  const j = { ...tpl, ...base, virtual: false };
  const swap = s => (typeof s === "string" && old ? s.split(old).join(id) : s);
  j.controller = { ...j.controller, device_id: j.controller.device_id ? swap(j.controller.device_id) : "ESP32-" + id };
  j.route_board = { ...j.route_board, id: j.route_board.id ? swap(j.route_board.id) : "RB_" + id, routes: [] };
  j.approach = { ...j.approach, exits: [], upstream: [] };
  if (j.source && j.source.type === "rtsp") j.source = { ...j.source, url: "" };
  return j;
}

function ensureReal(cfg, j) {                    // a junction switched from virtual to camera-equipped needs the full set of parts
  if (j.virtual) return;
  const tpl = clone(cfg.junctions.find(x => !x.virtual && x !== j && x.signal) || FALLBACK_REAL);
  for (const k of ["source", "roi", "stop_line", "approach", "signal", "controller", "route_board"]) if (j[k] == null) j[k] = clone(tpl[k] || FALLBACK_REAL[k]);
  if (j.approach && !j.approach.exits) j.approach.exits = [];
  if (j.route_board && !j.route_board.id) j.route_board.id = "RB_" + j.id;
  if (j.controller && !j.controller.device_id) j.controller.device_id = "ESP32-" + j.id;
}

function boardInfo(rb) {
  const w = rb.panels_cols * (rb.panel_px ? rb.panel_px[0] : 32), h = rb.panels_rows * (rb.panel_px ? rb.panel_px[1] : 16), n = (rb.routes || []).length;
  const per = n ? h / n : h;
  const layout = w < 96 || h < 64 ? "too small (needs at least 96 x 64 LEDs)" : n && per < 28 ? `too small for ${n} routes (needs 28 LEDs per route)` : per >= 44 ? "full layout (name, status, alternate)" : "compact layout (name coloured by status, then alternate or status)";
  return `${w} x ${h} LEDs, about ${rb.panels_cols * 320} x ${rb.panels_rows * 160} mm, ${rb.panels_cols * rb.panels_rows} panels; ${layout}`;
}

function mergeVision(draft, base, server) {       // geometry edited on the video is saved straight to the server: keep the editor in step
  for (const sj of server.junctions) for (const cfg of [draft, base]) {
    const j = cfg.junctions.find(x => x.id === sj.id);
    if (j) for (const k of ["roi", "stop_line", "calibration"]) j[k] = clone(sj[k]);
  }
}

const model = { clone, pget, pset, pattern, node, defaults, diff, nextId, refs, newJunction, boardInfo, mergeVision, ensureReal };

/* ===================================================================== DOM */
if (typeof document === "undefined") { root.ConfigEditor = { model }; return; }

function h(tag, attrs, ...kids) {
  const e = document.createElement(tag);
  for (const [k, v] of Object.entries(attrs || {})) {
    if (v == null || v === false) continue;
    if (k === "class") e.className = v;
    else if (k === "style") e.style.cssText = v;
    else if (k.startsWith("on")) e.addEventListener(k.slice(2), v);
    else if (k === "dataset") Object.assign(e.dataset, v);
    else if (["value", "checked", "disabled", "min", "max", "step", "type", "placeholder", "title", "id", "rows", "list", "name", "open", "spellcheck"].includes(k) && k !== "list") e[k] = v;
    else e.setAttribute(k, v);
  }
  kids.flat(9).forEach(c => { if (c != null && c !== false) e.append(c.nodeType ? c : document.createTextNode(String(c))); });
  return e;
}

const CSS = `
.ce{--b:var(--rule,#c8ccc7);font-size:14px}
.ce .tabs{display:flex;gap:2px;border-bottom:2px solid var(--b);margin-bottom:12px;flex-wrap:wrap}
.ce .tab{border:0;background:none;padding:8px 14px;cursor:pointer;border-bottom:3px solid transparent;margin-bottom:-2px;font:inherit}
.ce .tab.on{border-bottom-color:var(--blue,#2c5dbf);font-weight:600}
.ce .badge{display:inline-block;min-width:18px;padding:0 6px;margin-left:6px;border-radius:9px;background:var(--red,#c8362b);color:#fff;font-size:11px;text-align:center}
.ce .bar{position:sticky;bottom:0;z-index:5;display:flex;gap:10px;align-items:center;flex-wrap:wrap;background:var(--panel,#f4f5f2);border-top:2px solid var(--b);padding:10px 4px;margin-top:14px}
.ce .bar .st{flex:1}.ce .ok{color:var(--green,#23854a)}.ce .bad{color:var(--red,#c8362b)}.ce .dirty{color:#8a5a00}
.ce .split{display:grid;grid-template-columns:270px 1fr;gap:20px}@media(max-width:900px){.ce .split{grid-template-columns:1fr}}
.ce .list{max-height:520px;overflow:auto;border:1px solid var(--b);border-radius:4px;background:#fff}
.ce .item{display:flex;gap:8px;align-items:center;padding:7px 10px;cursor:pointer;border-bottom:1px solid #eee}
.ce .item.on{background:#e6edfb}.ce .item small{color:var(--muted,#5c686e)}.ce .item b{min-width:32px}
.ce .pill{font-size:11px;padding:0 7px;border-radius:9px;background:#dde3df}.ce .pill.cam{background:#dbe8ff}
.ce details{border-top:1px solid var(--b);padding:8px 0}.ce summary{cursor:pointer;font-weight:600;padding:2px 0}
.ce .grid{display:grid;grid-template-columns:repeat(auto-fill,minmax(230px,1fr));gap:10px 16px;margin-top:8px}
.ce .f{display:flex;flex-direction:column;gap:2px}.ce .f>label{font-size:12px;color:var(--muted,#5c686e)}
.ce .f .help{font-size:11.5px;color:var(--muted,#5c686e)}.ce .f.wide{grid-column:1/-1}
.ce input[type=text],.ce input[type=number],.ce input[type=time],.ce input[type=date],.ce select,.ce textarea{width:100%;padding:5px 7px;border:1px solid #aab1ac;border-radius:3px;background:#fff;font:inherit}
.ce .f.err input,.ce .f.err select,.ce .f.err textarea,.ce .c.err input,.ce .c.err select{border-color:var(--red,#c8362b);background:#fff4f2}
.ce .msg{color:var(--red,#c8362b);font-size:12px}
.ce .unit{display:flex;gap:6px;align-items:center}.ce .unit span{color:var(--muted,#5c686e);font-size:12px;white-space:nowrap}
.ce table{border-collapse:collapse;width:100%;margin-top:6px}.ce th{font-size:11.5px;color:var(--muted,#5c686e);text-align:left;padding:2px 6px 2px 0;font-weight:500}
.ce td{padding:3px 6px 3px 0;vertical-align:top}.ce .chips{display:flex;flex-wrap:wrap;gap:4px;align-items:center;border:1px solid #aab1ac;border-radius:3px;background:#fff;padding:3px}
.ce .chip{background:#e6edfb;border-radius:9px;padding:0 4px 0 8px;display:inline-flex;gap:4px;align-items:center}.ce .chip button{border:0;background:none;cursor:pointer;padding:0 3px}
.ce .chips input{border:0!important;width:90px!important;min-width:60px;padding:2px!important}
.ce .x{border:0;background:none;color:var(--red,#c8362b);cursor:pointer;font-size:16px;padding:0 4px}
.ce .row{display:flex;gap:8px;flex-wrap:wrap;align-items:center;margin:8px 0}.ce .note{font-size:12.5px;color:var(--muted,#5c686e)}
.ce .toast{position:fixed;right:18px;bottom:70px;background:#1b2226;color:#fff;padding:9px 14px;border-radius:4px;z-index:50}
.ce .modal{position:fixed;inset:0;background:rgba(0,0,0,.45);z-index:40;display:flex;align-items:center;justify-content:center}
.ce .modal>div{background:#fff;border-radius:6px;padding:18px;max-width:760px;width:92%;max-height:80vh;overflow:auto}
.ce .diffrow{font:12.5px/1.5 Consolas,monospace;border-bottom:1px dotted #ddd;padding:2px 0}.ce .del{color:#a12;text-decoration:line-through}.ce .add{color:#136f3a}
.ce textarea.json{font:12px/1.4 Consolas,monospace;height:360px}
`;

const REF = {
  "roads.*.from": "junctions", "roads.*.to": "junctions",
  "junctions.*.approach.upstream": "junctions*", "junctions.*.approach.exits.*.road_id": "exitRoads",
  "junctions.*.route_board.routes.*.road_id": "exitRoads", "junctions.*.route_board.routes.*.destination": "junctionsOpt",
  "junctions.*.signal.main_group": "groups",
};
const UNIT = [["_kmh", "km/h"], ["_vph", "veh/h"], ["_s", "s"], ["_m", "m"], ["_px", "px"]];
const LABEL = { imgsz: "Image size (px)", conf: "Confidence threshold", iou: "Overlap threshold (IoU)", max_fps: "Max frames per second", half: "Half precision (fp16)", require_gpu: "Require a GPU",
  lat: "Latitude", lon: "Longitude", panels_cols: "Panels across", panels_rows: "Panels down", green_min: "Min green", green_max: "Max green", default_green: "Default green", all_red: "All-red",
  groups_green: "Green groups", two_way: "Two-way", distance_m: "Length", speed_limit_kmh: "Speed limit", saturation_vph: "Main road capacity", cross_saturation_vph: "Cross road capacity",
  cross_demand_vph: "Cross road demand", cross_demand_rush_vph: "Cross road demand (rush hour)", turn_share: "Share", road_id: "Road", display_name: "Name (English)", display_name_kn: "Name (Kannada)",
  mqtt_host: "MQTT broker", mqtt_port: "MQTT port", mqtt_user: "MQTT user", mqtt_password: "MQTT password", device_id: "Device id", alt_route_threshold_s: "Alternate route must save",
  decision_interval_s: "Re-plan every", rush_hours: "Rush-hour windows", drop_frames: "Skip frames to stay real-time", meters_per_pixel: "Metres per pixel", coordinate_space: "Picture size (px)" };
const human = k => { if (LABEL[k]) return LABEL[k];  const w = k.replace(/_(s|m|kmh|vph|px)$/, "").replace(/_/g, " "); return (w[0].toUpperCase() + w.slice(1)).replace(/\bkn\b/i, "Kannada").replace(/\bmqtt\b/i, "MQTT").replace(/\brtsp\b/i, "RTSP").replace(/\bfps\b/i, "FPS"); };
const unitOf = k => (UNIT.find(u => k.endsWith(u[0])) || [])[1];
const RERENDER = new Set(["virtual", "source.type", "controller.protocol", "panels_rows", "panels_cols", "adaptive", "type", "protocol", "from", "to"]);

function mount(el, opts) {
  const api = opts.api;
  const st = { schema: null, base: null, draft: null, errors: [], tab: "junctions", sel: 0, q: "", kind: "all", backups: null, dirty: false, vt: null, saving: false, toast: "" };
  el.classList.add("ce");
  if (!document.getElementById("ce-style")) document.head.append(h("style", { id: "ce-style" }, CSS));
  const body = h("div"), bar = h("div", { class: "bar" }), tabs = h("div", { class: "tabs" });
  el.replaceChildren(tabs, body, bar);

  const D = () => st.draft;
  const jIdx = () => Math.min(st.sel, D().junctions.length - 1);
  const J = () => D().junctions[jIdx()];
  const errsFor = prefix => st.errors.filter(e => e.path === prefix || e.path.startsWith(prefix + "."));
  const errAt = ps => st.errors.filter(e => e.path === ps);

  /* ------------------------------------------------------------ change tracking + validation */
  function changed() {
    st.dirty = JSON.stringify(st.draft) !== JSON.stringify(st.base);
    renderBar();
    clearTimeout(st.vt);
    st.vt = setTimeout(validate, 350);
  }
  async function validate() {
    try { const r = await api.validate(st.draft); st.errors = r.errors || []; } catch (e) { st.errors = [{ path: "", message: "Cannot reach the server to validate: " + e.message }]; }
    paintErrors(); renderBar(); renderTabs();
  }
  function paintErrors() {
    el.querySelectorAll("[data-path]").forEach(w => {
      const ps = w.dataset.path, es = errAt(ps);
      const isField = w.classList.contains("f") || w.classList.contains("c");
      w.classList.toggle("err", isField && es.length > 0);
      let m = w.querySelector(":scope > .msg");
      if (isField) {
        if (es.length) { if (!m) { m = h("div", { class: "msg" }); w.append(m); } m.textContent = es.map(e => e.message).join("; "); } else if (m) m.remove();
      } else {
        const n = errsFor(ps).length, s = w.querySelector(":scope > summary"); if (!s) return;
        let b = s.querySelector(".badge"); if (n) { if (!b) { b = h("span", { class: "badge" }); s.append(b); } b.textContent = n; } else if (b) b.remove();
      }
    });
    el.querySelectorAll(".item[data-jpath]").forEach(it => {
      const n = errsFor(it.dataset.jpath).length; let b = it.querySelector(".badge");
      if (n) { if (!b) { b = h("span", { class: "badge" }); it.append(b); } b.textContent = n; } else if (b) b.remove();
    });
  }

  /* ------------------------------------------------------------ generic field rendering */
  const ctxOptions = (key, path) => {
    const d = D(), jn = d.junctions;
    const jo = () => jn.map(j => ({ value: j.id, label: `${j.id} - ${j.name}` }));
    if (key === "junctions") return { options: jo() };
    if (key === "junctionsOpt") return { options: [{ value: "", label: "(next junction)" }, ...jo()] };
    if (key === "junctions*") return { options: jo().filter(o => o.value !== jn[+path[1]].id), multi: true };
    if (key === "exitRoads") { const me = jn[+path[1]].id; return { options: d.roads.filter(r => r.from === me).map(r => ({ value: r.id, label: `${r.id}${r.name ? " - " + r.name : ""} (to ${r.to})` })) }; }
    if (key === "groups") return { options: distinct(jn[+path[1]].signal.phases.flatMap(p => p.groups_green)).map(g => ({ value: g, label: g })) };
    return null;
  };

  function wrap(path, key, sn, inner, opt = {}) {
    const ps = path.concat(key).join(".");
    const u = unitOf(String(key));
    const label = opt.label || human(String(key));
    const w = h("div", { class: "f" + (opt.wide ? " wide" : ""), dataset: { path: ps } },
      opt.compact ? null : h("label", {}, label),
      u ? h("div", { class: "unit" }, inner, h("span", {}, u)) : inner,
      opt.compact ? null : (sn.description ? h("div", { class: "help" }, sn.description) : null));
    if (opt.compact) { w.className = "c"; if (sn.description) w.title = sn.description; }
    return w;
  }

  function field(obj, key, sn, path, opt = {}) {
    const n = node(st.schema, sn), full = path.concat(key), ps = full.join("."), pat = pattern(full);
    let val = obj[key];
    const set = v => { obj[key] = v; if (RERENDER.has(String(key)) || RERENDER.has(pat.split(".").slice(-2).join("."))) { changed(); renderBody(); } else changed(); };
    if (opts.custom && opts.custom[pat]) return opts.custom[pat](obj, key, n, path, wrap, set, opt);
    const refKey = REF[pat], ref = refKey && ctxOptions(refKey, full);
    if (ref && ref.multi) {
      const chosen = new Set(val || []);
      const box = h("div", { class: "chips" }, ref.options.length ? ref.options.map(o => h("label", { style: "display:inline-flex;gap:4px;margin-right:8px" },
        h("input", { type: "checkbox", checked: chosen.has(o.value), onchange: e => { e.target.checked ? chosen.add(o.value) : chosen.delete(o.value); set([...chosen]); } }), o.label)) : h("span", { class: "note" }, "no other junctions"));
      return wrap(path, key, n, box, opt);
    }
    if (ref || n.enum) {
      const options = ref ? ref.options : n.enum.map(v => ({ value: v, label: v }));
      const cur = val == null ? "" : val;
      const opts2 = options.some(o => o.value === cur) ? options : [{ value: cur, label: cur === "" ? "(choose)" : cur + " (not found)" }, ...options];
      const sel = h("select", { onchange: e => set(e.target.value) }, opts2.map(o => h("option", { value: o.value, selected: o.value === cur }, o.label)));
      return wrap(path, key, n, sel, opt);
    }
    if (n.type === "boolean") return wrap(path, key, n, h("input", { type: "checkbox", checked: !!val, onchange: e => set(e.target.checked), style: "width:auto;align-self:flex-start" }), opt);
    if (n.type === "integer" || n.type === "number") {
      const inp = h("input", { type: "number", value: val == null ? "" : val, min: n.minimum ?? (n.exclusiveMinimum != null ? n.exclusiveMinimum : undefined), max: n.maximum,
        step: n.type === "integer" ? 1 : "any", placeholder: n.nullable ? "(not set)" : undefined,
        oninput: e => { const t = e.target.value; set(t === "" ? (n.nullable ? null : 0) : Number(t)); } });
      return wrap(path, key, n, inp, opt);
    }
    if (n.type === "string") {
      const id = key === "id" && (pat === "junctions.*.id" || pat === "roads.*.id");
      const inp = h("input", { type: "text", value: val ?? "", spellcheck: false });
      if (id) inp.addEventListener("change", e => renameId(pat, obj, e.target.value, val, inp)); else inp.addEventListener("input", e => set(e.target.value));
      return wrap(path, key, n, inp, opt);
    }
    if (n.type === "array" && node(st.schema, n.items).type === "string") return wrap(path, key, n, chips(val || [], set, ref, pat === "settings.holidays" ? "date" : "text"), opt);
    if (n.type === "array" && node(st.schema, n.items).type === "object" && node(st.schema, n.items).properties) return wrapBlock(path, key, n, table(val, node(st.schema, n.items), full, opt.table || {}), opt);
    if (n.type === "object" && n.additionalProperties && !n.properties) return wrapBlock(path, key, n, kv(val || {}, set), opt);
    if (n.type === "object" && n.properties) return h("details", { open: true, dataset: { path: ps } }, h("summary", {}, human(String(key))), sn.description ? h("div", { class: "note" }, sn.description) : null, object(val, n, full, opt.sub || {}));
    // fallback: arrays of arrays, etc. -> small JSON box
    const ta = h("textarea", { rows: 2, spellcheck: false, value: JSON.stringify(val ?? null) });
    ta.addEventListener("change", e => { try { set(JSON.parse(e.target.value)); ta.style.borderColor = ""; } catch (x) { ta.style.borderColor = "#c8362b"; } });
    return wrap(path, key, n, ta, { ...opt, wide: true });
  }

  const wrapBlock = (path, key, n, inner, opt) => h("div", { class: "f wide", dataset: { path: path.concat(key).join(".") } }, h("label", {}, human(String(key))), inner, n.description ? h("div", { class: "help" }, n.description) : null);

  function object(obj, n, path, sub = {}) {
    const g = h("div", { class: "grid" });
    for (const [k, v] of Object.entries(n.properties || {})) {
      if (sub.only && !sub.only.includes(k)) continue;
      if (sub.skip && sub.skip.includes(k)) continue;
      if (sub.hide && sub.hide(obj, k)) continue;
      if (!(k in obj)) obj[k] = defaults(st.schema, v) ?? (node(st.schema, v).nullable ? null : "");
      const f = field(obj, k, v, path, sub.opt && sub.opt[k]);
      if (f.tagName === "DETAILS" || (f.classList && f.classList.contains("wide"))) f.style.gridColumn = "1/-1";
      g.append(f);
    }
    return g;
  }

  function chips(arr, set, ref, type) {
    const list = arr.slice();
    const box = h("div", { class: "chips" });
    const dl = ref ? "dl" + Math.random().toString(36).slice(2, 7) : null;
    const draw = () => {
      box.replaceChildren(...list.map((v, i) => h("span", { class: "chip" }, v, h("button", { title: "remove", onclick: () => { list.splice(i, 1); set(list.slice()); draw(); } }, "x"))));
      const inp = h("input", { type: type, placeholder: "add..." });
      if (dl) { inp.setAttribute("list", dl); box.append(h("datalist", { id: dl }, ref.options.map(o => h("option", { value: o.value })))); }
      const add = () => { const v = inp.value.trim(); if (v && !list.includes(v)) { list.push(v); set(list.slice()); draw(); box.querySelector("input").focus(); } };
      inp.addEventListener("keydown", e => { if (e.key === "Enter" || e.key === ",") { e.preventDefault(); add(); } });
      inp.addEventListener("change", add);
      box.append(inp);
    };
    draw();
    return box;
  }

  function kv(o, set) {
    const wrapEl = h("div");
    const draw = () => {
      const t = h("table", {}, ...Object.entries(o).map(([k, v]) => h("tr", {},
        h("td", {}, h("input", { type: "text", value: k, onchange: e => { const nk = e.target.value.trim(); if (nk && nk !== k && !(nk in o)) { const c = {}; for (const [a, b] of Object.entries(o)) c[a === k ? nk : a] = b; Object.keys(o).forEach(x => delete o[x]); Object.assign(o, c); set(o); draw(); } } })),
        h("td", {}, h("input", { type: "number", step: "any", value: v, oninput: e => { o[k] = Number(e.target.value); set(o); } })),
        h("td", {}, h("button", { class: "x", onclick: () => { delete o[k]; set(o); draw(); } }, "x")))));
      wrapEl.replaceChildren(t, h("button", { onclick: () => { let n = "new"; while (n in o) n += "_"; o[n] = 1; set(o); draw(); } }, "+ Add"));
    };
    draw();
    return wrapEl;
  }

  function table(arr, itemNode, path, o = {}) {
    const props = Object.entries(itemNode.properties).filter(([k, v]) => { const t = node(st.schema, v); return (!o.columns || o.columns.includes(k)) && t.type !== "object"; });
    const cols = o.columns ? o.columns.map(c => props.find(p => p[0] === c)).filter(Boolean) : props;
    const wrapEl = h("div", { style: "overflow-x:auto" });
    const draw = () => {
      const t = h("table", {}, h("tr", {}, cols.map(([k]) => h("th", {}, human(k))), h("th")));
      arr.forEach((row, i) => t.append(h("tr", {}, cols.map(([k, v]) => h("td", {}, field(row, k, v, path.concat(i), { compact: true }))),
        h("td", {}, h("button", { class: "x", title: "remove row", onclick: () => { arr.splice(i, 1); changed(); renderBody(); } }, "x")))));
      wrapEl.replaceChildren(t, h("div", { class: "row" }, h("button", { onclick: () => { arr.push(o.newItem ? o.newItem(arr) : defaults(st.schema, itemNode)); changed(); renderBody(); } }, "+ Add row"), ...(o.extra || []).map(f => f(arr))));
    };
    draw();
    return wrapEl;
  }

  /* ------------------------------------------------------------ id renames keep every reference in step */
  function renameId(pat, obj, newId, oldId, inp) {
    newId = newId.trim();
    const isJ = pat === "junctions.*.id", list = isJ ? D().junctions : D().roads;
    if (!newId || list.some(x => x !== obj && x.id === newId)) { inp.value = oldId; toast(newId ? `'${newId}' is already used` : "id cannot be empty"); return; }
    obj.id = newId;
    const n = isJ ? refs.renameJunction(D(), oldId, newId) : refs.renameRoad(D(), oldId, newId);
    changed(); renderBody(); toast(n ? `Renamed ${oldId} to ${newId}; updated ${n} reference${n > 1 ? "s" : ""}` : `Renamed ${oldId} to ${newId}`);
  }

  /* ------------------------------------------------------------ tabs */
  function renderTabs() {
    const cnt = p => errsFor(p).length;
    const T = [["junctions", "Junctions", cnt("junctions")], ["roads", "Roads", cnt("roads")], ["settings", "Settings", cnt("settings")], ["json", "Advanced (JSON)", 0], ["history", "Backups", 0]];
    tabs.replaceChildren(...T.map(([k, t, n]) => h("button", { class: "tab" + (st.tab === k ? " on" : ""), onclick: () => { st.tab = k; if (k === "history") loadBackups(); renderTabs(); renderBody(); } }, t, n ? h("span", { class: "badge" }, n) : null)));
  }
  function renderBar() {
    const nd = st.dirty ? diff(st.base, st.draft).length : 0, ne = st.errors.length;
    bar.replaceChildren(
      h("div", { class: "st" }, ne ? h("span", { class: "bad" }, `${ne} problem${ne > 1 ? "s" : ""} to fix before saving`) : h("span", { class: "ok" }, "Valid"), "  ",
        st.dirty ? h("span", { class: "dirty" }, `${nd} unsaved change${nd === 1 ? "" : "s"}`) : h("span", { class: "note" }, "no unsaved changes")),
      h("button", { disabled: !st.dirty, onclick: review }, "Review changes"),
      h("button", { disabled: !st.dirty, onclick: () => { st.draft = clone(st.base); st.dirty = false; st.errors = []; renderAll(); validate(); } }, "Discard"),
      h("button", { class: "primary", disabled: !st.dirty || ne > 0 || st.saving, onclick: save }, st.saving ? "Saving..." : "Save and apply"));
  }
  function toast(msg) { st.toast = msg; el.querySelectorAll(".toast").forEach(t => t.remove()); const t = h("div", { class: "toast" }, msg); el.append(t); setTimeout(() => t.remove(), 3500); }

  /* ------------------------------------------------------------ Junctions tab */
  function renderJunctions() {
    const d = D(), q = st.q.toLowerCase();
    const items = d.junctions.map((j, i) => [j, i]).filter(([j]) => (st.kind === "all" || (st.kind === "real") === !j.virtual) && (!q || (j.id + " " + j.name).toLowerCase().includes(q)));
    const list = h("div", { class: "list" }, items.length ? items.map(([j, i]) => h("div", { class: "item" + (i === jIdx() ? " on" : ""), dataset: { jpath: `junctions.${i}` }, onclick: () => { st.sel = i; renderBody(); } },
      h("b", {}, j.id), h("small", { style: "flex:1;overflow:hidden;text-overflow:ellipsis;white-space:nowrap" }, j.name), h("span", { class: "pill" + (j.virtual ? "" : " cam") }, j.virtual ? "virtual" : "camera"))) : h("div", { class: "note", style: "padding:10px" }, "No junctions match."));
    const left = h("div", {},
      h("div", { class: "row", style: "margin-top:0" }, h("input", { type: "text", placeholder: "Search junctions...", value: st.q, oninput: e => { st.q = e.target.value; const pos = e.target.selectionStart; renderBody(); const i = body.querySelector("input[type=text]"); if (i) { i.focus(); i.setSelectionRange(pos, pos); } } }),
        h("select", { onchange: e => { st.kind = e.target.value; renderBody(); } }, [["all", "All"], ["real", "With camera"], ["virtual", "Virtual"]].map(([v, t]) => h("option", { value: v, selected: st.kind === v }, t)))),
      list,
      h("div", { class: "row" }, h("button", { onclick: () => addJunction("real") }, "+ Junction with camera"), h("button", { onclick: () => addJunction("virtual") }, "+ Virtual neighbour")),
      map());
    body.replaceChildren(h("div", { class: "split" }, left, h("div", { id: "ce-detail" }, d.junctions.length ? junctionDetail() : h("p", { class: "note" }, "No junctions yet. Add one on the left."))));
    paintErrors();
  }
  function addJunction(kind) {
    const j = newJunction(D(), kind); D().junctions.push(j); st.sel = D().junctions.length - 1; st.q = ""; st.kind = "all";
    changed(); renderBody(); toast(`Added ${j.id}. ${kind === "real" ? "Add roads from it in the Roads tab, then fill its exits and board." : "Connect it with roads in the Roads tab."}`);
  }
  function map() {
    const N = D().junctions; if (!N.length) return h("div");
    const lat = N.map(n => n.lat), lon = N.map(n => n.lon), x0 = Math.min(...lon), x1 = Math.max(...lon), y0 = Math.min(...lat), y1 = Math.max(...lat);
    const P = n => [20 + (n.lon - x0) / ((x1 - x0) || 1) * 230, 100 - (n.lat - y0) / ((y1 - y0) || 1) * 80], by = Object.fromEntries(N.map(n => [n.id, n]));
    const svg = document.createElementNS("http://www.w3.org/2000/svg", "svg"); svg.setAttribute("viewBox", "0 0 270 120"); svg.style.cssText = "width:100%;background:#fff;border:1px solid #c8ccc7;border-radius:4px;margin-top:8px";
    const add = (tag, a, txt) => { const e = document.createElementNS("http://www.w3.org/2000/svg", tag); for (const [k, v] of Object.entries(a)) e.setAttribute(k, v); if (txt) e.textContent = txt; svg.append(e); return e; };
    D().roads.forEach(r => { if (by[r.from] && by[r.to]) { const a = P(by[r.from]), b = P(by[r.to]); add("line", { x1: a[0], y1: a[1], x2: b[0], y2: b[1], stroke: "#9aa29d", "stroke-width": 2 }); } });
    N.forEach((n, i) => { const [x, y] = P(n); const c = add("circle", { cx: x, cy: y, r: n.virtual ? 8 : 11, fill: i === jIdx() ? "#2c5dbf" : n.virtual ? "#8a948e" : "#23854a", stroke: "#1b2226", style: "cursor:pointer" }); c.addEventListener("click", () => { st.sel = i; renderBody(); }); add("text", { x, y: y + 3.5, "text-anchor": "middle", fill: "#fff", "font-size": 8, style: "pointer-events:none" }, n.id); });
    return svg;
  }

  function junctionDetail() {
    const d = D(), i = jIdx(), j = J(), jn = node(st.schema, st.schema.$defs.Junction), P = ["junctions", i], real = !j.virtual;
    ensureReal(d, j);
    const sec = (title, key, inner, open = true) => h("details", { open, dataset: { path: P.concat(key).join(".") } }, h("summary", {}, title), inner);
    const sub = (k, extra = {}) => object(j[k], node(st.schema, jn.properties[k]), P.concat(k), extra);
    const out = [h("div", { class: "row", style: "margin-top:0" }, h("h3", { style: "margin:0;flex:1" }, `${j.id} - ${j.name}`),
      h("button", { onclick: dup }, "Duplicate"), h("button", { onclick: () => del(j.id) }, "Delete"))];
    out.push(sec("General", "id", object(j, jn, P, { only: ["id", "name", "lat", "lon", "virtual"] })));
    if (real) {
      out.push(sec("Video source", "source", sub("source", { hide: (o, k) => (k === "path" && o.type !== "file") || (k === "url" && o.type !== "rtsp") || ((k === "loop" || k === "drop_frames") && o.type !== "file") })));
      out.push(sec("Vehicle detection (YOLO)", "processing", sub("processing"), false));
      out.push(sec("Zone, stop line and calibration", "roi", geometry(j, P)));
      out.push(sec("Traffic levels", "thresholds", sub("thresholds"), false));
      out.push(sec("Approach and exits", "approach", approach(j, P)));
      out.push(sec("Signal", "signal", signal(j, P)));
      out.push(sec("Field controller (ESP32)", "controller", sub("controller", { hide: (o, k) => (k.startsWith("mqtt_") && o.protocol !== "mqtt") || (k.startsWith("http_") && o.protocol !== "http") }), false));
      out.push(sec("Route board", "route_board", board(j, P)));
    } else out.push(h("p", { class: "note" }, "A virtual junction has no camera or signal: it stands in for a neighbour whose traffic state you set by hand on the dashboard."));
    return h("div", {}, out);
  }

  function geometry(j, P) {
    const cal = j.calibration, four = cal.image_points && cal.image_points.length === 4;
    const btn = (t, m) => h("button", { onclick: () => opts.gotoLive && opts.gotoLive(j.id, m) }, t);
    return h("div", {},
      h("p", { class: "note" }, `Zone: ${j.roi.polygon.length} points on a ${j.roi.coordinate_space.join(" x ")} picture. Stop line: (${j.stop_line.p1.map(Math.round)}) to (${j.stop_line.p2.map(Math.round)}). Calibration: ${four ? "4-point (accurate)" : `flat ${cal.meters_per_pixel.toFixed(3)} m per pixel`}.`),
      h("div", { class: "row" }, btn("Draw zone on video", "roi"), btn("Draw stop line", "stop"), btn("Measure distance", "cal"), btn("Calibrate (4 points)", "cal4")),
      h("p", { class: "note" }, "These are drawn on the live video and saved immediately. Unsaved changes made here are kept."),
      h("details", { dataset: { path: P.concat("roi").join(".") } }, h("summary", {}, "Exact numbers (advanced)"),
        object(j.roi, node(st.schema, st.schema.$defs.ROI), P.concat("roi")), object(j.stop_line, node(st.schema, st.schema.$defs.StopLine), P.concat("stop_line")), object(j.calibration, node(st.schema, st.schema.$defs.Calibration), P.concat("calibration"))));
  }

  function approach(j, P) {
    const a = j.approach, an = node(st.schema, st.schema.$defs.Approach), ex = a.exits, sum = () => Math.round(ex.reduce((s, e) => s + (+e.turn_share || 0), 0) * 100) / 100;
    const info = h("span", { class: sum() === 1 ? "ok" : "bad" }, `shares add up to ${sum()}`);
    const t = table(ex, node(st.schema, st.schema.$defs.Exit), P.concat("approach", "exits"), {
      newItem: arr => ({ road_id: (D().roads.find(r => r.from === j.id && !arr.some(e => e.road_id === r.id)) || {}).id || "", direction: "STRAIGHT", turn_share: 0.5 }),
      extra: [() => info, arr => h("button", { onclick: () => { arr.forEach(e => { e.turn_share = Math.round(100 / arr.length) / 100; }); if (arr.length) arr[0].turn_share = Math.round((1 - arr.slice(1).reduce((s, e) => s + e.turn_share, 0)) * 100) / 100; changed(); renderBody(); } }, "Split evenly"),
        () => h("button", { onclick: () => addRoadFrom(j) }, "+ New road from " + j.id)] });
    return h("div", {}, object(a, an, P.concat("approach"), { skip: ["exits"] }), h("div", { class: "f wide", dataset: { path: P.concat("approach", "exits").join(".") } }, h("label", {}, "Exits (which roads the approach feeds)"), t, h("div", { class: "help" }, an.properties.exits.description)));
  }
  function addRoadFrom(j) {
    const to = prompt("Create a road from " + j.id + " to which junction? (id)", (D().junctions.find(x => x.id !== j.id) || {}).id || ""); if (!to) return;
    if (!D().junctions.some(x => x.id === to)) return toast(`No junction '${to}'`);
    D().roads.push(newRoad(j.id, to)); changed(); renderBody(); toast(`Added road ${D().roads[D().roads.length - 1].id}`);
  }
  function newRoad(from, to) {
    const ids = new Set(D().roads.map(r => r.id)), base = `R_${from}_${to}`;
    let id = base, n = 2; while (ids.has(id)) id = `${base}_${n++}`;
    return { id, name: "", from, to, two_way: true, distance_m: 500, speed_limit_kmh: 40, lanes: 2 };
  }

  function signal(j, P) {
    const sg = j.signal, sn = node(st.schema, st.schema.$defs.Signal), groups = () => distinct(sg.phases.flatMap(p => p.groups_green));
    const cycle = sg.phases.reduce((s, p) => s + p.default_green + p.yellow + p.all_red, 0);
    const conf = h("div", {}, ...sg.conflicts.map((c, i) => h("div", { class: "row", style: "margin:2px 0" },
      ...[0, 1].map(k => h("select", { onchange: e => { c[k] = e.target.value; changed(); } }, groups().concat(groups().includes(c[k]) ? [] : [c[k]]).map(g => h("option", { value: g, selected: g === c[k] }, g)))),
      h("span", { class: "note" }, "never green together"), h("button", { class: "x", onclick: () => { sg.conflicts.splice(i, 1); changed(); renderBody(); } }, "x"))),
      h("button", { onclick: () => { const g = groups(); sg.conflicts.push([g[0] || "MAIN", g[1] || g[0] || "CROSS"]); changed(); renderBody(); } }, "+ Add pair"));
    const phases = table(sg.phases, node(st.schema, st.schema.$defs.Phase), P.concat("signal", "phases"), {
      newItem: arr => ({ id: "P" + (arr.length + 1), name: "PHASE_" + (arr.length + 1), groups_green: [], green_min: 10, green_max: 45, default_green: 20, yellow: 4, all_red: 2, adaptive: false }),
      extra: [() => h("span", { class: "note" }, `one full cycle at default greens: ${cycle} s`)] });
    return h("div", {}, object(sg, sn, P.concat("signal"), { skip: ["phases", "conflicts"] }),
      h("div", { class: "f wide", dataset: { path: P.concat("signal", "phases").join(".") } }, h("label", {}, "Phases (the signal cycle, in order)"), phases, h("div", { class: "help" }, "Yellow at least 3 s, all-red at least 1 s. Groups are free names such as MAIN or CROSS; a group used by two phases at once must not be listed as conflicting.")),
      h("div", { class: "f wide", dataset: { path: P.concat("signal", "conflicts").join(".") } }, h("label", {}, "Groups that must never be green together"), conf));
  }

  function board(j, P) {
    const rb = j.route_board, bn = node(st.schema, st.schema.$defs.RouteBoard), info = h("p", { class: "note" }, boardInfo(rb));
    const fill = () => {
      let n = 0;
      for (const e of j.approach.exits) if (!rb.routes.some(r => r.road_id === e.road_id)) {
        const road = D().roads.find(r => r.id === e.road_id) || {}, dest = D().junctions.find(x => x.id === road.to) || {};
        rb.routes.push({ road_id: e.road_id, display_name: road.name || dest.name || e.road_id, display_name_kn: "", direction: e.direction, destination: "" }); n++;
      }
      changed(); renderBody(); toast(n ? `Added ${n} route${n > 1 ? "s" : ""} from the exits. Type the names as they should appear.` : "Every exit already has a route.");
    };
    return h("div", {}, object(rb, bn, P.concat("route_board"), { skip: ["routes", "panel_px"] }), info,
      h("div", { class: "f wide", dataset: { path: P.concat("route_board", "routes").join(".") } }, h("label", {}, "Board lines (one per exit road)"),
        table(rb.routes, node(st.schema, st.schema.$defs.BoardRoute), P.concat("route_board", "routes"), { extra: [() => h("button", { onclick: fill }, "Fill from exits")] }),
        h("div", { class: "help" }, "Kannada names are optional. Check them with a Kannada speaker.")));
  }

  function dup() {
    const src = J(), c = clone(src), id = nextId("J", D().junctions.map(x => x.id));
    const swap = s => (typeof s === "string" ? s.split(src.id).join(id) : s);
    c.id = id; c.name = src.name + " (copy)";
    if (!c.virtual) { c.controller.device_id = swap(c.controller.device_id); c.route_board.id = swap(c.route_board.id); c.approach.exits = []; c.route_board.routes = []; c.approach.upstream = []; }
    D().junctions.push(c); st.sel = D().junctions.length - 1; changed(); renderBody(); toast(`Duplicated as ${id}. Exits and board lines were cleared: add roads first.`);
  }
  function del(id) {
    const imp = refs.impactOfJunction(D(), id);
    const msg = `Delete ${id}?` + (imp.roads.length ? `\n\nThis also removes ${imp.roads.length} road(s) (${imp.roads.join(", ")}).` : "") +
      (imp.exits ? `\n${imp.exits} exit(s) using them are removed and the remaining turn shares are rebalanced.` : "") + (imp.routes ? `\n${imp.routes} board line(s) are removed.` : "") +
      (imp.upstream ? `\n${imp.upstream} upstream link(s) are removed.` : "") + (imp.destinations ? `\n${imp.destinations} board destination(s) are cleared.` : "");
    if (!(opts.confirm || window.confirm)(msg)) return;
    refs.deleteJunction(D(), id); st.sel = Math.max(0, Math.min(st.sel, D().junctions.length - 1)); changed(); renderBody(); toast(`Deleted ${id}`);
  }

  /* ------------------------------------------------------------ Roads tab */
  function renderRoads() {
    const d = D(), q = st.q.toLowerCase(), rn = node(st.schema, st.schema.$defs.Road);
    const rows = d.roads.map((r, i) => [r, i]).filter(([r]) => !q || (r.id + r.name + r.from + r.to).toLowerCase().includes(q));
    const cols = ["id", "name", "from", "to", "two_way", "distance_m", "speed_limit_kmh", "lanes"];
    const t = h("table", {}, h("tr", {}, cols.map(c => h("th", {}, human(c))), h("th")),
      rows.map(([r, i]) => h("tr", { dataset: { rpath: "roads." + i } }, cols.map(c => h("td", {}, field(r, c, rn.properties[c], ["roads", i], { compact: true }))),
        h("td", { style: "white-space:nowrap" }, h("button", { title: "swap start and end", onclick: () => { [r.from, r.to] = [r.to, r.from]; changed(); renderBody(); } }, "swap"),
          h("button", { class: "x", title: "delete road", onclick: () => delRoad(r.id) }, "x")))));
    body.replaceChildren(h("div", { class: "row", style: "margin-top:0" }, h("input", { type: "text", placeholder: "Search roads...", value: st.q, style: "max-width:260px", oninput: e => { st.q = e.target.value; const p = e.target.selectionStart; renderBody(); const i = body.querySelector("input[type=text]"); if (i) { i.focus(); i.setSelectionRange(p, p); } } }),
      h("button", { onclick: () => { const a = d.junctions[0], b = d.junctions[1] || a; if (!a) return toast("Add junctions first"); d.roads.push(newRoad(a.id, b.id)); changed(); renderBody(); } }, "+ Add road"),
      h("span", { class: "note" }, `${d.roads.length} roads. Two-way roads can be driven both ways. Renaming an id updates every exit and board line that uses it.`)),
      h("div", { style: "overflow-x:auto" }, t));
    paintErrors();
  }
  function delRoad(id) {
    const imp = refs.impactOfRoads(D(), [id]);
    if (!(opts.confirm || window.confirm)(`Delete road ${id}?` + (imp.exits || imp.routes ? `\n\nThis also removes ${imp.exits} exit(s) and ${imp.routes} board line(s) that use it.` : ""))) return;
    refs.deleteRoads(D(), [id]); changed(); renderBody();
  }

  /* ------------------------------------------------------------ Settings tab */
  function renderSettings() {
    const s = D().settings, sn = node(st.schema, st.schema.$defs.Settings);
    const rush = (obj, key, n, path, wrapf, set) => {
      const list = obj[key], box = h("div");
      const draw = () => box.replaceChildren(...list.map((w, i) => h("div", { class: "row", style: "margin:2px 0" }, h("input", { type: "time", value: w[0], style: "width:auto", onchange: e => { w[0] = e.target.value; set(list); } }), "to",
        h("input", { type: "time", value: w[1], style: "width:auto", onchange: e => { w[1] = e.target.value; set(list); } }), h("button", { class: "x", onclick: () => { list.splice(i, 1); set(list); draw(); } }, "x"))),
        h("button", { onclick: () => { list.push(["08:00", "10:00"]); set(list); draw(); } }, "+ Add window"));
      draw();
      return wrapf(path, key, n, box, { wide: true });
    };
    const saved = opts.custom; opts.custom = { ...(saved || {}), "settings.rush_hours": rush };
    body.replaceChildren(object(s, sn, ["settings"]));
    opts.custom = saved; paintErrors();
  }

  /* ------------------------------------------------------------ Advanced JSON + Backups */
  function renderJson() {
    const ta = h("textarea", { class: "json", spellcheck: false, value: JSON.stringify(D(), null, 2) }), msg = h("p", { class: "msg" });
    body.replaceChildren(h("p", { class: "note" }, "The whole configuration as text, for copy/paste, bulk edits or importing another site's file. Apply to load it into the forms (nothing is saved until you press Save and apply)."), ta,
      h("div", { class: "row" }, h("button", { class: "primary", onclick: () => { try { st.draft = JSON.parse(ta.value); msg.textContent = ""; changed(); toast("Loaded into the forms"); } catch (e) { msg.textContent = "Not valid JSON: " + e.message; } } }, "Apply to forms"),
        h("button", { onclick: () => { ta.value = JSON.stringify(D(), null, 2); msg.textContent = ""; } }, "Reset text"),
        h("button", { onclick: () => { const a = h("a", { href: URL.createObjectURL(new Blob([JSON.stringify(D(), null, 2)], { type: "application/json" })), download: "map.json" }); a.click(); } }, "Download"),
        h("label", { class: "note" }, "Import file: ", h("input", { type: "file", accept: ".json", onchange: e => { const f = e.target.files[0]; if (f) f.text().then(t => { ta.value = t; }); } }))), msg);
  }
  async function loadBackups() { try { st.backups = await api.backups(); } catch (e) { st.backups = []; } if (st.tab === "history") renderBody(); }
  function renderHistory() {
    const b = st.backups;
    body.replaceChildren(h("p", { class: "note" }, "A copy of the previous configuration is kept every time you save. Restoring replaces the running configuration (cameras restart)."),
      b == null ? h("p", {}, "Loading...") : !b.length ? h("p", { class: "note" }, "No backups yet.") : h("table", {}, h("tr", {}, h("th", {}, "Saved"), h("th", {}, "File"), h("th")),
        b.map(x => h("tr", {}, h("td", {}, new Date(x.ts * 1000).toLocaleString()), h("td", {}, x.name), h("td", {}, h("button", { onclick: () => compare(x.name) }, "Compare with current"), h("button", { onclick: () => restore(x.name) }, "Restore"))))));
  }
  async function compare(name) { const old = await api.backup(name); modal(`${name} compared with the current forms`, diffList(diff(old, D())), "This is what would change if you restored this backup and re-applied your current edits."); }
  async function restore(name) {
    if (st.dirty && !(opts.confirm || window.confirm)("You have unsaved changes; restoring discards them. Continue?")) return;
    try { await api.restore(name); await reload(); toast("Restored " + name); } catch (e) { toast("Restore failed: " + e.message); }
  }

  /* ------------------------------------------------------------ review / save */
  const friendly = (path, cfg) => path.map((k, i) => {
    if (typeof k === "string" && k.startsWith("#")) return k.slice(1);
    if (/^\d+$/.test(String(k))) { const parent = pget(cfg, path.slice(0, i)); const v = pget(cfg, path.slice(0, i + 1)); return v && v.id ? v.id : "#" + (+k + 1); }
    return human(String(k)).toLowerCase();
  }).join(" > ");
  const fmt = v => (v === undefined ? "(none)" : typeof v === "object" ? JSON.stringify(v).slice(0, 80) : String(v));
  function diffList(ds) { return h("div", {}, ds.slice(0, 80).map(d => h("div", { class: "diffrow" }, friendly(d.path, D()) + ": ", h("span", { class: "del" }, fmt(d.from)), " -> ", h("span", { class: "add" }, fmt(d.to)))), ds.length > 80 ? h("p", { class: "note" }, `and ${ds.length - 80} more`) : null); }
  function modal(title, content, foot) {
    const m = h("div", { class: "modal", onclick: e => { if (e.target === m) m.remove(); } }, h("div", {}, h("h3", { style: "margin-top:0" }, title), content, foot ? h("p", { class: "note" }, foot) : null, h("div", { class: "row" }, h("button", { onclick: () => m.remove() }, "Close"))));
    el.append(m); return m;
  }
  function review() { modal("Changes since the last save", diffList(diff(st.base, st.draft)), "Saving restarts the cameras and control loops (a few seconds)."); }
  async function save() {
    st.saving = true; renderBar();
    try {
      await api.save(st.draft);
      st.base = clone(st.draft); st.dirty = false; st.errors = [];
      toast("Saved and applied"); if (opts.onApplied) opts.onApplied();
    } catch (e) {
      if (e.errors && e.errors.length) { st.errors = e.errors; paintErrors(); renderTabs(); toast("The server rejected the configuration: see the marked fields"); }
      else toast("Save failed: " + e.message);
    }
    st.saving = false; renderBar();
  }

  /* ------------------------------------------------------------ lifecycle */
  function renderBody() { ({ junctions: renderJunctions, roads: renderRoads, settings: renderSettings, json: renderJson, history: renderHistory })[st.tab](); paintErrors(); }
  function renderAll() { renderTabs(); renderBody(); renderBar(); }
  async function reload() { const cfg = await api.config(); st.base = clone(cfg); st.draft = clone(cfg); st.dirty = false; st.errors = []; renderAll(); validate(); }
  async function refresh() {                          // called after geometry was saved on the live video
    const server = await api.config(); mergeVision(st.draft, st.base, server); changed(); if (st.tab === "junctions") renderBody();
  }
  window.addEventListener("beforeunload", e => { if (st.dirty) { e.preventDefault(); e.returnValue = ""; } });
  (async () => { try { st.schema = await api.schema(); await reload(); } catch (e) { el.replaceChildren(h("p", { class: "bad" }, "Could not load the configuration: " + e.message)); } })();
  return { refresh, reload, state: st, validate, toast, renderAll };
}

root.ConfigEditor = { mount, model };
})(typeof window !== "undefined" ? window : globalThis);
