// Drives static/config_editor.js in jsdom against the real pydantic schema and map.json.  usage: node config_editor_test.js schema.json cfg.json
const fs = require("fs"), path = require("path"), assert = require("assert");
const { JSDOM } = require(process.env.JSDOM_PATH || "jsdom");
const schema = JSON.parse(fs.readFileSync(process.argv[2])), cfg0 = JSON.parse(fs.readFileSync(process.argv[3]));
const dom = new JSDOM('<!doctype html><body><div id="root"></div></body>', { pretendToBeVisual: true, runScripts: "outside-only" });
const w = dom.window; w.URL.createObjectURL = () => "blob:x"; w.eval(fs.readFileSync(path.join(__dirname, "..", "static", "config_editor.js"), "utf-8"));
const same = (a, b, m) => assert.strictEqual(JSON.stringify(a), JSON.stringify(b), m);
const tick = ms => new Promise(r => setTimeout(r, ms));
const $ = (s, r) => (r || w.document).querySelector(s), $$ = (s, r) => [...(r || w.document).querySelectorAll(s)];
const fire = (e, t) => e.dispatchEvent(new w.Event(t, { bubbles: true }));
const setVal = (e, v, t = "input") => { e.value = v; fire(e, t); };
const clickBtn = txt => { const b = $$("button").find(x => x.textContent.trim() === txt); assert(b, "no button " + txt); b.click(); return b; };
const calls = { validate: [], save: [] };
let validateErrors = [], saveError = null;
const api = {
  schema: async () => schema, config: async () => JSON.parse(JSON.stringify(cfg0)),
  validate: async c => { calls.validate.push(c); return { ok: !validateErrors.length, errors: validateErrors }; },
  save: async c => { calls.save.push(c); if (saveError) { const e = new Error("bad"); e.errors = saveError; throw e; } },
  backups: async () => [{ name: "map_20260101_100000.json", ts: 1767261600, size: 1000 }], backup: async () => JSON.parse(JSON.stringify(cfg0)), restore: async () => {},
};
const wentLive = [];
const ed = w.ConfigEditor.mount($("#root"), { api, confirm: () => true, gotoLive: (id, m) => wentLive.push([id, m]), onApplied: () => wentLive.push("applied") });
const D = () => ed.state.draft;
const selectJunction = id => { const it = $$(".item").find(x => x.querySelector("b").textContent === id); assert(it, "no junction " + id); it.click(); };

(async () => {
  await tick(60);
  // 1. list + generated fields
  assert.strictEqual($$(".item").length, 5, "five junctions listed");
  selectJunction("J1");
  const imgsz = $('[data-path="junctions.1.processing.imgsz"] input');
  assert(imgsz, "imgsz field generated from the schema");
  assert.strictEqual(imgsz.min, "64"); assert.strictEqual(imgsz.max, "2560");
  assert(/far-away/.test($('[data-path="junctions.1.processing.imgsz"]').textContent), "help text from the schema");
  assert(/Image size/.test($('[data-path="junctions.1.processing.imgsz"] label').textContent));
  assert(!$('[data-path="junctions.1.source.path"]'), "file path hidden for sim source");
  { const rb = cfg0.junctions[1].route_board, w = rb.panels_cols * 32, h = rb.panels_rows * 16;
    assert(new RegExp(`${w} x ${h} LEDs`).test($("#ce-detail").textContent), "board size info (from the real map.json, not a hardcoded number)"); }
  // 2. editing marks dirty, validates (debounced), review lists the change by id
  setVal(imgsz, "960");
  assert.strictEqual(D().junctions[1].processing.imgsz, 960); assert(ed.state.dirty);
  assert(/1 unsaved change/.test($(".bar").textContent));
  await tick(450); assert(calls.validate.length >= 1 && calls.validate.at(-1).junctions[1].processing.imgsz === 960, "validate called with the draft");
  clickBtn("Review changes"); assert(/J1/.test($(".modal").textContent) && /960/.test($(".modal").textContent), "diff names the junction"); clickBtn("Close");
  // 3. conditional fields
  const type = $('[data-path="junctions.1.source.type"] select'); setVal(type, "file", "change");
  assert($('[data-path="junctions.1.source.path"]') && $('[data-path="junctions.1.source.drop_frames"]'), "file fields appear"); assert(!$('[data-path="junctions.1.source.url"]'));
  setVal($('[data-path="junctions.1.source.type"] select'), "rtsp", "change"); assert($('[data-path="junctions.1.source.url"]') && !$('[data-path="junctions.1.source.path"]'));
  setVal($('[data-path="junctions.1.source.type"] select'), "sim", "change");
  // 4. add junctions
  clickBtn("+ Junction with camera"); assert.strictEqual(D().junctions.length, 6);
  const nj = D().junctions[5]; assert.strictEqual(nj.id, "J5"); assert.strictEqual(nj.controller.device_id, "ESP32-J5"); assert.strictEqual(nj.route_board.id, "RB_J5"); same(nj.approach.exits, []);
  clickBtn("+ Virtual neighbour"); assert(D().junctions[6].virtual && D().junctions[6].id === "J6");
  // 5. rename cascades
  selectJunction("J2"); const idInp = $('[data-path="junctions.2.id"] input'); setVal(idInp, "J9", "change");
  assert(D().roads.filter(r => r.from === "J9" || r.to === "J9").length === 2, "roads follow the rename"); assert(!D().roads.some(r => r.from === "J2" || r.to === "J2"));
  setVal($('[data-path="junctions.2.id"] input'), "J1", "change"); assert.strictEqual(D().junctions[2].id, "J9", "duplicate id refused");
  // 6. delete cascades (and shares stay at 1)
  selectJunction("J3"); clickBtn("Delete");
  assert(!D().junctions.some(j => j.id === "J3") && !D().roads.some(r => r.id === "R_J1_J3" || r.id === "R_J3_J4"), "roads of J3 removed");
  const j1 = D().junctions.find(j => j.id === "J1"); assert.strictEqual(j1.approach.exits.length, 1); assert.strictEqual(j1.approach.exits[0].turn_share, 1); assert.strictEqual(j1.route_board.routes.length, 1);
  // 7. server-reported errors are shown on the right field and list item
  validateErrors = [{ path: "junctions.1.roi.polygon", message: "J1: ROI needs at least 3 points" }];
  ed.validate(); await tick(30);
  assert.strictEqual($('.item[data-jpath="junctions.1"] .badge').textContent, "1"); selectJunction("J1");
  const f = $('[data-path="junctions.1.roi.polygon"]'); assert(f && f.classList.contains("err") && /ROI needs/.test(f.textContent), "field marked");
  assert($(".bar .bad") && $(".bar button.primary").disabled, "save disabled while there are problems");
  validateErrors = []; ed.validate(); await tick(30); assert(!$(".bar button.primary").disabled);
  // 8. save, including a server rejection
  saveError = [{ path: "roads.0.to", message: "road R_J0_J1: unknown junction 'X'" }]; clickBtn("Save and apply"); await tick(30);
  assert(ed.state.dirty && ed.state.errors.length === 1, "rejected save keeps the edits and shows the error");
  saveError = null; await ed.validate(); clickBtn("Save and apply"); await tick(30);
  assert(!ed.state.dirty && wentLive.includes("applied"), "saved");
  // 9. roads tab
  clickBtn("Roads"); const rows0 = $$("tr[data-rpath]").length; assert.strictEqual(rows0, D().roads.length);
  clickBtn("+ Add road"); assert.strictEqual($$("tr[data-rpath]").length, rows0 + 1);
  const r0 = D().roads[0], from0 = r0.from, to0 = r0.to; $$("button").find(b => b.textContent === "swap").click(); assert(D().roads[0].from === to0 && D().roads[0].to === from0);
  // 10. settings + json
  clickBtn("Settings"); assert.strictEqual($$('[data-path="settings.rush_hours"] input[type=time]').length, 4);
  clickBtn("+ Add window"); assert.strictEqual(D().settings.rush_hours.length, 3);
  const wt = $('[data-path="settings.class_weights"]'); assert(wt && $$("input", wt).length >= 16, "class weights editor");
  clickBtn("Advanced (JSON)"); const ta = $("textarea.json"); const c2 = JSON.parse(ta.value); c2.settings.decision_interval_s = 9; ta.value = JSON.stringify(c2); clickBtn("Apply to forms");
  assert.strictEqual(D().settings.decision_interval_s, 9);
  ta.value = "{oops"; clickBtn("Apply to forms"); assert(/Not valid JSON/.test($(".msg").textContent));
  // 11. backups + discard
  clickBtn("Backups"); await tick(30); assert(/map_20260101_100000/.test($(".ce").textContent));
  clickBtn("Discard"); assert(!ed.state.dirty && D().junctions.length === 6);
  // 12. geometry edits made on the video are merged, not overwritten
  clickBtn("Junctions"); selectJunction("J1"); setVal($('[data-path="junctions.1.name"] input'), "Renamed");
  const server = JSON.parse(JSON.stringify(cfg0)); server.junctions[1].roi.polygon = [[1, 1], [9, 1], [9, 9]]; api.config = async () => server;
  await ed.refresh(); same(D().junctions[1].roi.polygon, [[1, 1], [9, 1], [9, 9]]); assert.strictEqual(D().junctions[1].name, "Renamed"); assert(ed.state.dirty);
  // 13. pure helpers
  const M = w.ConfigEditor.model;
  same(M.pattern(["junctions", 3, "route_board", "routes", 0, "road_id"]), "junctions.*.route_board.routes.*.road_id");
  assert.strictEqual(M.diff({ a: [{ id: "x", v: 1 }] }, { a: [{ id: "x", v: 2 }] })[0].path.join("."), "a.#x.v");
  console.log("config editor: all checks passed");
  process.exit(0);
})().catch(e => { console.error(e); process.exit(1); });
