// JS vs Python parity for the Power Pod <-> Strip connection sim. Run: node tools_parity_check.js
const path = require("path"), cp = require("child_process"), fs = require("fs");
const dir = __dirname;
require(path.join(dir, "conn_core.js"));
const C = globalThis.CONN;
globalThis.CONN_SCHEMA = JSON.parse(fs.readFileSync(path.join(dir, "connection_telemetry_schema.json"), "utf8"));
let fails = 0, checks = 0;
function eq(a, b, what) {
  checks++;
  const sa = C.canonical(a === undefined ? null : a), sb = C.canonical(b === undefined ? null : b);
  if (sa !== sb) { fails++; console.log("MISMATCH", what, "\n  js:", sa.slice(0, 600), "\n  py:", sb.slice(0, 600)); }
}
const PY = "import sys, json; sys.path.insert(0, " + JSON.stringify(dir) + "); import connection_protocol as cp; import plant_sim.bay62_state as st\n";
function pyRun(code, input) {
  const pre = input !== undefined ? "DATA = json.loads(" + JSON.stringify(JSON.stringify(input)) + ")\n" : "";
  const body = PY + pre + code.split("json.load(sys.stdin)").join("DATA");
  return JSON.parse(cp.execFileSync("python3", ["-"], {input: body, maxBuffer: 1e9}).toString());
}

// 1. Canonical presets: JS evaluate vs Python evaluate, full result objects
const presets = C.canonicalPresets();
eq(presets, pyRun("print(json.dumps(cp.canonical_presets()))"), "preset definitions");
const stripMatrix = pyRun("print(json.dumps(st.bay62_interlock_matrix()))");
presets.forEach((p, i) => {
  const t = C.evaluateBay(C.bayInputs(62, p.bay62));
  eq([t.state, t.lamp_color, t.watts_may_flow, t.skin_pv_to_modules_kw, t.reasons],
     [stripMatrix[i].state, stripMatrix[i].lamp_color, stripMatrix[i].watts_may_flow, stripMatrix[i].skin_pv_to_modules_kw, stripMatrix[i].reasons],
     "preset " + p.id + " vs Strip bay62_interlock_matrix");
});

// 2. Scenario grid: presets x modes x gens x lateral/gland/island/equalize/junction combos
const scenarios = [];
for (const p of presets) for (const m of C.MODES) scenarios.push({preset: p.id, operating_mode: m});
for (const m of C.MODES) for (const g of ["GEN1_MANUAL", "GEN2_AUTO_MATE"])
  for (const la of [false, true]) for (const lb of [false, true]) for (const gl of [true, false])
    for (const isl of [false, true]) for (const eqd of ["to_trailer", "to_powerpack", "none"])
      for (const jn of [true, false]) for (const tele of [14, 17, 19])
        scenarios.push({preset: la ? "worn" : "healthy", operating_mode: m, generation: g, lateral_a_blown: la,
          lateral_b_blown: lb, gland_moisture_ok: gl, yard_island_flag: isl, equalize_request: eqd,
          trailer_junction_ok: jn, telescope_in: tele, regen_request: true, crank_walk_loop_ok: gl || jn,
          fleet_class: jn ? "diesel_pod" : "bev_semi_class",
          apron_bays: lb ? {"61": {left_foot_closed: true, right_foot_closed: true, trailer_present: true, fault_latched: true},
                            "65": {left_foot_closed: true, right_foot_closed: false, trailer_present: true}} : {}});
const pyScn = pyRun("scns = json.load(sys.stdin)\nout=[]\nfor s in scns:\n    r = cp.evaluate(s)\n    f = cp.build_chain([cp.build_frame(r, 'p', cp._ts(0))])[0]\n    out.append([r, f, cp.validate_frame(f)])\nprint(json.dumps(out))", scenarios);
scenarios.forEach((s, i) => {
  const r = C.evaluate(s);
  const f = C.buildChain([C.buildFrame(r, "p", C.ts(0))])[0];
  eq(r, pyScn[i][0], "evaluate #" + i + " " + JSON.stringify(s));
  eq(f, pyScn[i][1], "frame #" + i);
  eq(C.validateFrame(f), pyScn[i][2], "validate #" + i);
});

// 3. Sequencer: every state x every action, both generations (reach states by prefixes)
const prefixes = {UNCOUPLED_SAFE: [], KINGPIN_LATCHED: ["LATCH_KINGPIN"], HV_PLUG_SEATED: ["LATCH_KINGPIN", "SEAT_HV_PLUG"],
  HVIL_CONTINUITY_OK: ["LATCH_KINGPIN", "SEAT_HV_PLUG", "VERIFY_HVIL"],
  PRECHARGE_COMPLETE: ["LATCH_KINGPIN", "SEAT_HV_PLUG", "VERIFY_HVIL", "PRECHARGE"],
  TRACTION_READY: ["LATCH_KINGPIN", "SEAT_HV_PLUG", "VERIFY_HVIL", "PRECHARGE", "ENABLE_TRACTION"],
  HVIL_OPEN_TRIP: ["LATCH_KINGPIN", "SEAT_HV_PLUG", "VERIFY_HVIL", "PRECHARGE", "OPEN_HVIL"],
  SEQUENCE_VIOLATION: ["SEAT_HV_PLUG"],
  PLUG_REMOVED_HOT_FAULT: ["LATCH_KINGPIN", "SEAT_HV_PLUG", "VERIFY_HVIL", "PRECHARGE", "ENABLE_TRACTION", "UNPLUG"]};
const seqCases = [];
for (const g of ["GEN1_MANUAL", "GEN2_AUTO_MATE"]) for (const st of Object.keys(prefixes)) for (const a of C.ACTIONS)
  seqCases.push({gen: g, actions: prefixes[st].concat([a])});
// exhaustive sequences up to length 4
(function rec(seq) { if (seq.length) for (const g of ["GEN1_MANUAL", "GEN2_AUTO_MATE"]) seqCases.push({gen: g, actions: seq.slice()});
  if (seq.length === 4) return; for (const a of C.ACTIONS) rec(seq.concat([a])); })([]);
const pySeq = pyRun("cs = json.load(sys.stdin)\nprint(json.dumps([cp.run_sequence(c['actions'], c['gen']) for c in cs]))", seqCases);
seqCases.forEach((c, i) => eq(C.runSequence(c.actions, c.gen), pySeq[i], "sequence " + c.gen + " " + c.actions.join(",")));

// 4. Demo audit chain + digests
const pyChain = pyRun("print(json.dumps(cp.demo_chain()))");
const jsChain = C.demoChain();
eq(jsChain, pyChain, "demo chain frames");
jsChain.forEach((f, i) => eq(f.frame_hash, pyChain[i].frame_hash, "digest " + i));
if (!C.verifyChain(pyChain).ok) { fails++; console.log("JS failed to verify Python chain"); }
const pyVer = pyRun("fr = json.load(sys.stdin)\nprint(json.dumps(cp.verify_chain(fr)))", jsChain);
if (!pyVer.ok) { fails++; console.log("Python failed to verify JS chain"); }
checks += 2;
const tam = C.demoChain(); tam[5].state = "CONDUCTING"; tam[5].lamp_color = "green"; tam[5].watts_may_flow = true;
const tv = C.verifyChain(tam); checks++; if (tv.ok || tv.bad_index !== 5) { fails++; console.log("tamper not detected", tv); }
const pyTam = pyRun("fr = json.load(sys.stdin)\nprint(json.dumps(cp.verify_chain(fr)))", tam);
eq(tv, pyTam, "tamper verdict");
const rm = C.demoChain(); rm.splice(3, 1); checks++; if (C.verifyChain(rm).ok) { fails++; console.log("removed frame not detected"); }
checks++; if (C.sha256("abc") !== "ba7816bf8f01cfea414140de5dae2223b00361a396177a9cb410ff61f20015ad") { fails++; console.log("sha256 vector"); }
checks++; if (C.formatSoc(null) !== "\u2014") { fails++; console.log("formatSoc"); }
checks++; if (jsChain.some(f => f.soc_pct !== null)) { fails++; console.log("soc not null"); }

// 5. Strip isolation_check agreement
for (const k of ["FAULT", "WORN"]) {
  const iso = pyRun("print(json.dumps(st.isolation_check(62, (61, 63), '" + k + "')))");
  const r = C.evaluate({bay62: k === "FAULT" ? {left_foot_closed: true, right_foot_closed: true, trailer_present: true, fault_latched: true}
                                            : {left_foot_closed: true, right_foot_closed: true, trailer_present: true, wear_count: 100, wear_threshold: 100}});
  const run = r.stage1.run;
  checks += 2;
  if (!iso.pass || run.conducting_bays.length !== iso.full_run_conducting || C.canonical(run.isolated_bays) !== C.canonical(iso.full_run_isolated))
    { fails++; console.log("isolation mismatch", k, iso, run.conducting_bays.length, run.isolated_bays); }
}

console.log(fails ? "PARITY FAILED: " + fails + " of " + checks : "PARITY OK: " + checks + " comparisons, 0 mismatches (" +
  presets.length + " canonical presets, " + scenarios.length + " scenario combos, " + seqCases.length +
  " sequencer sequences, " + jsChain.length + "-frame demo chain digests, tamper, isolation)");
process.exit(fails ? 1 : 0);
