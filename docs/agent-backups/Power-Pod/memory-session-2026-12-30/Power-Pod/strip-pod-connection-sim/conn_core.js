/* conn_core.js - exact JS port of the mirrored bay62_state.py + connection_protocol.py,
   plus pure-JS SHA-256 (works over file://, no secure-context WebCrypto needed).
   Inlined into power-pod-strip-connection-sim.html and tested with Node by tools_parity_check.js. */
(function (root) {
"use strict";

/* ---------------- Strip Electrical bay62_state.py port ---------------- */
const LAMPS = {
  CONDUCTING: {color: "green", watts_may_flow: true},
  IDLE: {color: "dim", watts_may_flow: false},
  WORN: {color: "amber", watts_may_flow: false},
  FAULT: {color: "red", watts_may_flow: false}
};
const CONTRACT = "bay-telemetry/v1";
function bayInputs(bay_id, d) {
  d = d || {};
  const wt = (d.wear_threshold === undefined) ? null : d.wear_threshold;
  return {
    bay_id: bay_id,
    left_foot_closed: !!d.left_foot_closed,
    right_foot_closed: !!d.right_foot_closed,
    on_seam: !!d.on_seam,
    flooded_or_iced: !!d.flooded_or_iced,
    wear_count: (d.wear_count === undefined) ? 0 : Math.trunc(d.wear_count),
    wear_threshold: wt,
    fault_latched: !!d.fault_latched,
    skin_pv_kw: (d.skin_pv_kw === undefined) ? 0.0 : Number(d.skin_pv_kw),
    trailer_present: !!d.trailer_present
  };
}
function isWorn(b) { return b.wear_threshold !== null && b.wear_count >= b.wear_threshold; }
function evaluateBay(b) {
  const reasons = [];
  let state;
  if (b.fault_latched) { state = "FAULT"; reasons.push("fault latch set"); }
  else if (isWorn(b)) { state = "WORN"; reasons.push("wear counter " + b.wear_count + " >= threshold " + b.wear_threshold); }
  else {
    let ok = true;
    if (!(b.left_foot_closed && b.right_foot_closed)) {
      ok = false;
      if (b.left_foot_closed !== b.right_foot_closed) reasons.push("cocked trailer: only one foot closed; both feet must close");
      else reasons.push("no gear on cassette: both feet open");
    }
    if (b.on_seam) { ok = false; reasons.push("shoe on seam: seam is dead rubber"); }
    if (b.flooded_or_iced) { ok = false; reasons.push("pan flooded or iced: plunger cannot compress (weather, not a lamp)"); }
    state = ok ? "CONDUCTING" : "IDLE";
    if (ok) reasons.push("both feet closed, off seam, pan clear, not worn, no fault");
  }
  const lamp = LAMPS[state];
  const conducts = lamp.watts_may_flow;
  const skin = b.trailer_present ? b.skin_pv_kw : 0.0;
  return {contract: CONTRACT, bay_id: b.bay_id, state: state, lamp_color: lamp.color,
    watts_may_flow: conducts, pad_watts_allowed: conducts, bidirectional: conducts,
    skin_pv_to_modules_kw: skin, lamp_loop: "own non-HV loop", reasons: reasons,
    inputs: JSON.parse(JSON.stringify(b))};
}

/* ---------------- connection_protocol.py port ---------------- */
const GENESIS = "0".repeat(64);
const TARGET_BAY = 62;
const WINDOW_BAYS = [60, 61, 62, 63, 64, 65, 66];
const RUN_DOORS_EST = 201;
const TELESCOPE_PUBLISHED_IN = [14, 17, 19];
const MODES = ["DROPPED_TRAILER_DOCK", "HITCHED_AT_DOCK", "ROAD_PROPEL_REGEN"];
const GENS = ["GEN1_MANUAL", "GEN2_AUTO_MATE"];
const FLEET_CLASSES = ["straight_diesel", "diesel_pod", "bev_semi_class"];
const EQUALIZE_DIRS = ["to_trailer", "to_powerpack", "none"];
const SEQ_ORDER = ["UNCOUPLED_SAFE", "KINGPIN_LATCHED", "HV_PLUG_SEATED", "HVIL_CONTINUITY_OK", "PRECHARGE_COMPLETE", "TRACTION_READY"];
const SEQ_FAULTS = ["HVIL_OPEN_TRIP", "SEQUENCE_VIOLATION", "PLUG_REMOVED_HOT_FAULT"];
const SEQ_STATES = SEQ_ORDER.concat(SEQ_FAULTS);
const ACTIONS = ["LATCH_KINGPIN", "SEAT_HV_PLUG", "VERIFY_HVIL", "PRECHARGE", "ENABLE_TRACTION", "OPEN_HVIL", "UNPLUG", "RESET"];
const HVIL_CAPPED = "HVIL_CAPPED_OPEN";
const STEP_NAMES = ["LATCH_KINGPIN", "SEAT_HV_PLUG", "VERIFY_HVIL", "PRECHARGE", "ENABLE_TRACTION"];

function zoneOf(i) { if (i >= 1 && i <= 100) return "A"; if (i >= 101 && i <= 201) return "B"; throw new Error("bay outside run"); }

function canonicalPresets() {
  const base = {bay_id: 62, trailer_present: true, skin_pv_kw: 0.0};
  const cases = [
    ["healthy", "Healthy both-feet clear", {left_foot_closed: true, right_foot_closed: true}],
    ["left_only", "Left-foot only (cocked trailer)", {left_foot_closed: true, right_foot_closed: false}],
    ["right_only", "Right-foot only (cocked trailer)", {left_foot_closed: false, right_foot_closed: true}],
    ["both_open", "Both open", {}],
    ["on_seam", "On-seam (dead rubber)", {left_foot_closed: true, right_foot_closed: true, on_seam: true}],
    ["flooded_iced", "Flooded/iced (weather, not a lamp)", {left_foot_closed: true, right_foot_closed: true, flooded_or_iced: true}],
    ["worn", "Worn (amber, snap cassette)", {left_foot_closed: true, right_foot_closed: true, wear_count: 500, wear_threshold: 500}],
    ["fault", "Fault-latched (red)", {left_foot_closed: true, right_foot_closed: true, fault_latched: true}],
    ["fault_worn", "Fault + worn (FAULT wins)", {fault_latched: true, wear_count: 900, wear_threshold: 500}],
    ["idle_skin_pv", "Pad IDLE with skin PV on trailer", {skin_pv_kw: 1.2}]
  ];
  return cases.map(c => ({id: c[0], label: c[1], bay62: Object.assign({}, base, c[2])}));
}
function healthyBay() { return {left_foot_closed: true, right_foot_closed: true, trailer_present: true}; }
const clone = o => JSON.parse(JSON.stringify(o));

function stage1(scn) {
  const mode = scn.operating_mode;
  const onRoad = mode === "ROAD_PROPEL_REGEN";
  const b62 = Object.assign({}, scn.bay62);
  if (onRoad) { b62.left_foot_closed = false; b62.right_foot_closed = false; b62.trailer_present = true; }
  const overrides = scn.apron_bays || {};
  const winIn = WINDOW_BAYS.map(i => {
    let d;
    if (i === TARGET_BAY) d = b62;
    else d = (overrides[String(i)] !== undefined) ? overrides[String(i)] : healthyBay();
    return bayInputs(i, d);
  });
  const laterals = {A: !!scn.lateral_a_blown, B: !!scn.lateral_b_blown};
  const window = winIn.map(bi => {
    const t = evaluateBay(bi);
    const z = zoneOf(bi.bay_id);
    const zok = !laterals[z];
    t.lateral_zone = z; t.lateral_zone_ok = zok;
    t.effective_watts_may_flow = !!(t.watts_may_flow && zok);
    return t;
  });
  const tgt = window.filter(t => t.bay_id === TARGET_BAY)[0];
  const run = [];
  for (let i = 1; i <= RUN_DOORS_EST; i++) {
    const bi = bayInputs(i, i === TARGET_BAY ? b62 : healthyBay());
    const t = evaluateBay(bi);
    const z = zoneOf(i);
    run.push([i, t.state, z, !!(t.watts_may_flow && !laterals[z])]);
  }
  const cassetteIso = run.filter(r => r[1] === "WORN" || r[1] === "FAULT").map(r => r[0]);
  const lateralIso = run.filter(r => laterals[r[2]]).map(r => r[0]);
  const isolated = Array.from(new Set(cassetteIso.concat(lateralIso))).sort((a, b) => a - b);
  const conducting = run.filter(r => r[3]).map(r => r[0]);
  return {target: tgt, window: window, laterals_blown: laterals, run: {
    contract: CONTRACT, doors_est: RUN_DOORS_EST, doors_label: "EST",
    conducting_bays: conducting, isolated_bays: isolated,
    cassette_isolated_bays: cassetteIso, lateral_isolated_bays: lateralIso,
    run_alive: conducting.length > 0,
    lateral_zone_layout: "TEST STAND-IN / SPEC PARAM: zone A doors 1-100, zone B doors 101-201",
    note: "one bay WORN/FAULT isolates that bay only; a blown lateral isolates its protection zone, not 201 doors"}};
}

function stage2(scn, s1) {
  const mode = scn.operating_mode;
  const onRoad = mode === "ROAD_PROPEL_REGEN";
  const tgt = s1.target;
  const glandOk = (scn.gland_moisture_ok === undefined) ? true : !!scn.gland_moisture_ok;
  const loopOk = (scn.crank_walk_loop_ok === undefined) ? true : !!scn.crank_walk_loop_ok;
  const junctionOk = (scn.trailer_junction_ok === undefined) ? true : !!scn.trailer_junction_ok;
  const tele = (scn.telescope_in === undefined) ? 17 : scn.telescope_in;
  if (TELESCOPE_PUBLISHED_IN.indexOf(tele) < 0) throw new Error("telescope_in must be 14, 17 or 19");
  const island = !!scn.yard_island_flag;
  const weatherIce = !!tgt.inputs.flooded_or_iced;
  const trailerPresent = !!tgt.inputs.trailer_present;
  const lateralOk = !!tgt.lateral_zone_ok;
  const reasons = [];
  let jumperOk = true;
  if (onRoad) { jumperOk = false; reasons.push("on road: gear up, shoe off the pad, jumper carries no dock energy"); }
  if (!glandOk) { jumperOk = false; reasons.push("gland moisture: wet tube blocks flow between shoe and trailer junction"); }
  if (!loopOk) { jumperOk = false; reasons.push("crank-walk service loop broken: jumper path open"); }
  if (!junctionOk) { jumperOk = false; reasons.push("trailer junction fault: modules path open"); }
  const padPathOk = !!tgt.watts_may_flow && lateralOk && jumperOk && trailerPresent;
  if (!tgt.watts_may_flow) reasons.push("pad bay " + TARGET_BAY + " is " + tgt.state + ": no pad watts");
  if (!lateralOk) reasons.push("lateral zone " + tgt.lateral_zone + " blown: its protection zone is isolated");
  const requested = (scn.equalize_request === undefined) ? "to_trailer" : scn.equalize_request;
  if (EQUALIZE_DIRS.indexOf(requested) < 0) throw new Error("bad equalize_request");
  let eq = "none";
  if (padPathOk && requested !== "none") {
    if (island && requested === "to_powerpack") reasons.push("yard island: external backfeed to powerpacks isolated (yard verb, not a pad lamp)");
    else eq = requested;
  } else if (padPathOk && requested === "none") reasons.push("equalize not requested");
  const skin = (trailerPresent && junctionOk) ? Number(tgt.inputs.skin_pv_kw) : 0.0;
  if (jumperOk && glandOk && loopOk && junctionOk && reasons.length === 0)
    reasons.push("jumper dry, loop intact, junction healthy");
  return {
    strip_ext: {gland_moisture_ok: glandOk, telescope_in: tele, lateral_zone_ok: lateralOk,
      equalize_dir: eq, weather_ice_flag: weatherIce, yard_island_flag: island},
    crank_walk_loop_ok: loopOk, trailer_junction_ok: junctionOk,
    steel_leg_bus: false,
    steel_leg_note: "steel landing-gear leg is NOT the bus; jumper runs inside the tubes",
    telescope_label: "PUBLISHED ANALOG (Jost travel 14 / 17 / 19 in)",
    jumper_path_ok: jumperOk, pad_path_ok: padPathOk,
    dock_charge_to_modules: eq === "to_trailer",
    backfeed_to_powerpack: eq === "to_powerpack",
    skin_pv_to_modules_kw: skin, reasons: reasons};
}

function newSequencer(gen) { return {state: "UNCOUPLED_SAFE", gen: gen || "GEN1_MANUAL", history: []}; }
function energized(s) { return s === "PRECHARGE_COMPLETE" || s === "TRACTION_READY"; }
function seqStep(seq, action) {
  if (ACTIONS.indexOf(action) < 0) throw new Error("unknown action " + action);
  const s = seq.state;
  const gen2 = seq.gen === "GEN2_AUTO_MATE";
  const ev = {action: action, from: s};
  if (action === "RESET") {
    if (energized(s)) ev.note = "reset refused while energized: open HVIL (break) first";
    else seq.state = "UNCOUPLED_SAFE";
  } else if (action === "OPEN_HVIL") {
    if (energized(s)) { seq.state = "HVIL_OPEN_TRIP"; ev.note = "break-before-make: HVIL opened while energized; contactors opened, 0 torque/regen"; }
    else if (SEQ_FAULTS.indexOf(s) >= 0) ev.note = "already tripped; reset to clear";
    else if (s === "HVIL_CONTINUITY_OK") { seq.state = "HV_PLUG_SEATED"; ev.note = "HVIL opened before energizing; back to plug seated"; }
    else ev.note = "HVIL already open; no change";
  } else if (action === "UNPLUG") {
    if (energized(s)) { seq.state = "PLUG_REMOVED_HOT_FAULT"; ev.note = "plug removed while energized: hot-unplug fault, contactors opened"; }
    else if (SEQ_FAULTS.indexOf(s) >= 0) ev.note = "already tripped; reset to clear";
    else if (s === "HV_PLUG_SEATED" || s === "HVIL_CONTINUITY_OK") { seq.state = "KINGPIN_LATCHED"; ev.note = "plug removed while de-energized"; }
    else ev.note = "no plug seated; no change";
  } else if (SEQ_FAULTS.indexOf(s) >= 0) {
    if (s === "SEQUENCE_VIOLATION") seq.state = "SEQUENCE_VIOLATION";
    ev.note = "fault latched (" + s + "): reset required";
  } else {
    const idx = SEQ_ORDER.indexOf(s);
    const want = {LATCH_KINGPIN: 0, SEAT_HV_PLUG: 1, VERIFY_HVIL: 2, PRECHARGE: 3, ENABLE_TRACTION: 4}[action];
    if (idx === want) {
      seq.state = SEQ_ORDER[want + 1];
      ev.note = (action === "SEAT_HV_PLUG" && gen2) ? "Gen 2 auto-mate coupler seated the HV contacts (FUTURE CONCEPT); HVIL still required next" : "advanced";
    } else if (idx > want) ev.note = "already done; no change";
    else { seq.state = "SEQUENCE_VIOLATION"; ev.note = "out of order: " + action + " attempted from " + s + " (expected " + STEP_NAMES[idx] + "); energization blocked"; }
  }
  ev.to = seq.state;
  seq.history.push(ev);
  return ev;
}
function runSequence(actions, gen) { const q = newSequencer(gen); (actions || []).forEach(a => seqStep(q, a)); return q; }

function hvilView(mode, seq) {
  const s = seq.state;
  if (mode === "DROPPED_TRAILER_DOCK")
    return {hitch_hop_state: HVIL_CAPPED, hvil_ok: false, tractor_coupled: false, axle2_enable: false, sequencer_state: s,
      note: "Gen 1 money case: dropped trailer charges on the strip; hitch hop intentionally open/capped"};
  const ready = s === "TRACTION_READY";
  return {hitch_hop_state: s, hvil_ok: ready, tractor_coupled: s !== "UNCOUPLED_SAFE",
    axle2_enable: !!(ready && mode === "ROAD_PROPEL_REGEN"), sequencer_state: s,
    note: ready ? "HVIL continuity OK, traction path enabled" : "HVIL loop closed end-to-end only in TRACTION_READY"};
}

const DEFAULT_SCENARIO = {preset: "healthy", operating_mode: "DROPPED_TRAILER_DOCK", generation: "GEN1_MANUAL",
  fleet_class: "diesel_pod", bay62: null, apron_bays: {}, lateral_a_blown: false, lateral_b_blown: false,
  gland_moisture_ok: true, crank_walk_loop_ok: true, trailer_junction_ok: true, telescope_in: 17,
  yard_island_flag: false, equalize_request: "to_trailer", regen_request: false, sequence: []};

function normalize(scn) {
  const s = clone(DEFAULT_SCENARIO);
  Object.assign(s, clone(scn || {}));
  if (MODES.indexOf(s.operating_mode) < 0) throw new Error("bad operating_mode");
  if (GENS.indexOf(s.generation) < 0) throw new Error("bad generation");
  if (FLEET_CLASSES.indexOf(s.fleet_class) < 0) throw new Error("bad fleet_class");
  if (s.bay62 === null || s.bay62 === undefined) {
    const pid = s.preset || "healthy";
    const m = canonicalPresets().filter(p => p.id === pid);
    if (!m.length) throw new Error("unknown preset " + pid);
    s.bay62 = m[0].bay62;
  }
  return s;
}

function evaluate(scn, seq) {
  const s = normalize(scn);
  const mode = s.operating_mode;
  if (!seq) seq = runSequence(s.sequence || [], s.generation);
  const s1 = stage1(s), s2 = stage2(s, s1), hv = hvilView(mode, seq);
  const podPresent = s.fleet_class === "diesel_pod";
  const regen = !!(mode === "ROAD_PROPEL_REGEN" && s.regen_request && hv.axle2_enable && podPresent);
  const propel = !!(mode === "ROAD_PROPEL_REGEN" && hv.axle2_enable && podPresent && !s.regen_request);
  const flows = {dock_to_trailer: !!s2.dock_charge_to_modules, trailer_to_powerpack: !!s2.backfeed_to_powerpack,
    skin_pv_to_modules: s2.skin_pv_to_modules_kw > 0, modules_to_pods_propel: propel, pods_regen_to_modules: regen,
    hitch_hop_hv_linked: !!(hv.hvil_ok && mode !== "DROPPED_TRAILER_DOCK")};
  const verdict = [];
  s1.target.reasons.forEach(r => verdict.push("Stage 1 bay " + TARGET_BAY + ": " + s1.target.state + " (" + s1.target.lamp_color + ") - " + r));
  s2.reasons.forEach(r => verdict.push("Stage 2: " + r));
  if (mode === "DROPPED_TRAILER_DOCK") verdict.push("Stage 3: dropped trailer - dock equalize + skin PV charge the trailer modules; hitch hop capped open");
  else if (mode === "HITCHED_AT_DOCK") verdict.push("Stage 3: hitched at dock - hitch hop " + hv.hitch_hop_state + "; dock energy still comes through the pad/jumper");
  else verdict.push("Stage 3: road - pad disconnected; " + (regen ? "regen into trailer modules (road regen, NOT dock charge)" :
    propel ? "pods propel from trailer modules" : "axle-2 pods disabled (" + (!podPresent ? "no Power Pods on this fleet class" : "HVIL not TRACTION_READY") + ")"));
  if (seq.history.length) { const last = seq.history[seq.history.length - 1];
    verdict.push("Sequencer: " + last.action + " " + last.from + " -> " + last.to + " (" + (last.note || "") + ")"); }
  return {scenario: s, stage1: s1, stage2: s2,
    stage3: Object.assign({operating_mode: mode, generation: s.generation,
      gen_badge: s.generation === "GEN1_MANUAL" ? "GEN 1 MANUAL HITCH HOP" : "FUTURE CONCEPT (NOT GEN 1)"}, hv,
      {regen_active: regen, propel_active: propel,
       regen_note: "Road regen is NOT dock charge: regen only flows on ROAD_PROPEL_REGEN with HVIL TRACTION_READY",
       history: seq.history}),
    flows: flows, verdict: verdict};
}

function buildFrame(result, event_id, timestamp_utc, unit_id) {
  unit_id = unit_id || "SIM-TRAILER-62";
  const t = result.stage1.target, run = result.stage1.run, s3 = result.stage3;
  const fr = {};
  ["contract", "bay_id", "state", "lamp_color", "watts_may_flow", "pad_watts_allowed", "bidirectional",
   "skin_pv_to_modules_kw", "lamp_loop", "reasons", "inputs"].forEach(k => fr[k] = clone(t[k]));
  fr.skin_pv_to_modules_kw = result.stage2.skin_pv_to_modules_kw;
  fr.run = {conducting_bays: run.conducting_bays.slice(), isolated_bays: run.isolated_bays.slice(), run_alive: run.run_alive};
  fr.strip_ext = clone(result.stage2.strip_ext);
  Object.assign(fr, {event_id: event_id, timestamp_utc: timestamp_utc, unit_id: unit_id,
    fleet_class: result.scenario.fleet_class, hvil_ok: s3.hvil_ok, hitch_hop_state: s3.hitch_hop_state,
    operating_mode: s3.operating_mode, generation: s3.generation, regen_active: s3.regen_active,
    axle2_enable: s3.axle2_enable, soc_pct: null,
    source: "SIM power-pod-strip-connection-sim - not a vehicle or yard log"});
  return fr;
}

/* ---------------- canonical JSON + pure SHA-256 (same as workbench pp_core.js) ---------------- */
function canonical(o) {
  if (o === null || o === undefined) return "null";
  if (typeof o === "boolean") return o ? "true" : "false";
  if (typeof o === "number") {
    if (!isFinite(o)) throw new Error("non-finite");
    const s = o.toFixed(6);
    return s === "-0.000000" ? "0.000000" : s;
  }
  if (typeof o === "string") return JSON.stringify(o);
  if (Array.isArray(o)) return "[" + o.map(canonical).join(",") + "]";
  const ks = Object.keys(o).sort();
  return "{" + ks.map(k => JSON.stringify(k) + ":" + canonical(o[k])).join(",") + "}";
}
function sha256(str) {
  const bytes = new TextEncoder().encode(str);
  const K = [0x428a2f98,0x71374491,0xb5c0fbcf,0xe9b5dba5,0x3956c25b,0x59f111f1,0x923f82a4,0xab1c5ed5,
   0xd807aa98,0x12835b01,0x243185be,0x550c7dc3,0x72be5d74,0x80deb1fe,0x9bdc06a7,0xc19bf174,
   0xe49b69c1,0xefbe4786,0x0fc19dc6,0x240ca1cc,0x2de92c6f,0x4a7484aa,0x5cb0a9dc,0x76f988da,
   0x983e5152,0xa831c66d,0xb00327c8,0xbf597fc7,0xc6e00bf3,0xd5a79147,0x06ca6351,0x14292967,
   0x27b70a85,0x2e1b2138,0x4d2c6dfc,0x53380d13,0x650a7354,0x766a0abb,0x81c2c92e,0x92722c85,
   0xa2bfe8a1,0xa81a664b,0xc24b8b70,0xc76c51a3,0xd192e819,0xd6990624,0xf40e3585,0x106aa070,
   0x19a4c116,0x1e376c08,0x2748774c,0x34b0bcb5,0x391c0cb3,0x4ed8aa4a,0x5b9cca4f,0x682e6ff3,
   0x748f82ee,0x78a5636f,0x84c87814,0x8cc70208,0x90befffa,0xa4506ceb,0xbef9a3f7,0xc67178f2];
  let H = [0x6a09e667,0xbb67ae85,0x3c6ef372,0xa54ff53a,0x510e527f,0x9b05688c,0x1f83d9ab,0x5be0cd19];
  const l = bytes.length, bitLen = l * 8;
  const withPad = new Uint8Array(((l + 9 + 63) >> 6) << 6);
  withPad.set(bytes); withPad[l] = 0x80;
  const dv = new DataView(withPad.buffer);
  dv.setUint32(withPad.length - 4, bitLen >>> 0, false);
  dv.setUint32(withPad.length - 8, Math.floor(bitLen / 4294967296), false);
  const W = new Uint32Array(64);
  const rotr = (x, n) => (x >>> n) | (x << (32 - n));
  for (let off = 0; off < withPad.length; off += 64) {
    for (let i = 0; i < 16; i++) W[i] = dv.getUint32(off + i * 4, false);
    for (let i = 16; i < 64; i++) {
      const s0 = rotr(W[i-15],7) ^ rotr(W[i-15],18) ^ (W[i-15] >>> 3);
      const s1 = rotr(W[i-2],17) ^ rotr(W[i-2],19) ^ (W[i-2] >>> 10);
      W[i] = (W[i-16] + s0 + W[i-7] + s1) >>> 0;
    }
    let [a,b,c,d,e,f,g,h] = H;
    for (let i = 0; i < 64; i++) {
      const S1 = rotr(e,6) ^ rotr(e,11) ^ rotr(e,25), ch = (e & f) ^ (~e & g);
      const t1 = (h + S1 + ch + K[i] + W[i]) >>> 0;
      const S0 = rotr(a,2) ^ rotr(a,13) ^ rotr(a,22), mj = (a & b) ^ (a & c) ^ (b & c);
      const t2 = (S0 + mj) >>> 0;
      h = g; g = f; f = e; e = (d + t1) >>> 0; d = c; c = b; b = a; a = (t1 + t2) >>> 0;
    }
    const hh = [a,b,c,d,e,f,g,h];
    H = H.map((x, i) => (x + hh[i]) >>> 0);
  }
  return H.map(x => x.toString(16).padStart(8, "0")).join("");
}
function frameHash(f) { const b = {}; for (const k in f) if (k !== "frame_hash") b[k] = f[k]; return sha256(canonical(b)); }
function buildChain(frames) {
  let prev = GENESIS; const out = [];
  for (const fr of frames) { const f = clone(fr); delete f.frame_hash; f.prev_hash = prev; f.frame_hash = frameHash(f); prev = f.frame_hash; out.push(f); }
  return out;
}

/* minimal draft-07 subset validator mirroring connection_protocol.validate_frame */
function isNum(x) { return typeof x === "number" && isFinite(x); }
function typeOk(x, t) {
  switch (t) { case "null": return x === null; case "number": return isNum(x);
    case "integer": return typeof x === "number" && Number.isInteger(x); case "string": return typeof x === "string";
    case "boolean": return typeof x === "boolean"; case "object": return x !== null && typeof x === "object" && !Array.isArray(x);
    case "array": return Array.isArray(x); }
  return false;
}
function check(v, p, path, errs) {
  const types = Array.isArray(p.type) ? p.type : [p.type];
  if (!types.some(t => typeOk(v, t))) { errs.push(path + ": wrong type (expected " + types.join("/") + ")"); return; }
  if (v === null) return;
  if (p.enum && !p.enum.some(e => e === v)) errs.push(path + ": " + JSON.stringify(v) + " not in enum");
  if (p.minimum !== undefined && isNum(v) && v < p.minimum) errs.push(path + ": below minimum");
  if (p.maximum !== undefined && isNum(v) && v > p.maximum) errs.push(path + ": above maximum");
  if (p.minLength !== undefined && typeof v === "string" && v.length < p.minLength) errs.push(path + ": too short");
  if (p.pattern && typeof v === "string" && !(new RegExp(p.pattern)).test(v)) errs.push(path + ": does not match pattern");
  if (typeOk(v, "object") && p.properties) {
    (p.required || []).forEach(k => { if (!(k in v)) errs.push(path + ": missing required field " + k); });
    if (p.additionalProperties === false) Object.keys(v).forEach(k => { if (!(k in p.properties)) errs.push(path + ": unexpected field " + k); });
    Object.keys(v).forEach(k => { if (k in p.properties) check(v[k], p.properties[k], path + "." + k, errs); });
  }
  if (Array.isArray(v) && p.items) v.forEach((x, i) => check(x, p.items, path + "[" + i + "]", errs));
}
function validateFrame(frame, schema) {
  schema = schema || root.CONN_SCHEMA;
  const errs = [];
  if (!schema) return ["schema not loaded"];
  check(frame, schema, "frame", errs);
  if (typeOk(frame, "object")) {
    const lamp = {CONDUCTING: "green", IDLE: "dim", WORN: "amber", FAULT: "red"};
    if (lamp[frame.state] && frame.lamp_color !== lamp[frame.state]) errs.push("frame: lamp_color does not match state");
    if (lamp[frame.state] && frame.watts_may_flow !== (frame.state === "CONDUCTING")) errs.push("frame: watts_may_flow does not match state");
    if (frame.regen_active && frame.operating_mode !== "ROAD_PROPEL_REGEN") errs.push("frame: regen_active outside ROAD_PROPEL_REGEN (regen is not dock charge)");
  }
  return errs;
}
function verifyChain(frames) {
  let prev = GENESIS;
  for (let i = 0; i < frames.length; i++) {
    const f = frames[i];
    const errs = validateFrame(f);
    if (errs.length) return {ok: false, checked: i, bad_index: i, reason: "schema: " + errs.join("; ")};
    if (f.prev_hash !== prev) return {ok: false, checked: i, bad_index: i, reason: "prev_hash mismatch (frame removed, inserted or reordered)"};
    if (frameHash(f) !== f.frame_hash) return {ok: false, checked: i, bad_index: i, reason: "frame_hash mismatch (frame content altered)"};
    prev = f.frame_hash;
  }
  return {ok: true, checked: frames.length, bad_index: null, reason: null, head_hash: prev};
}
function formatSoc(s) { return (s === null || s === undefined) ? "\u2014" : s.toFixed(1) + "%"; }
const pad2 = n => String(n).padStart(2, "0");
function ts(i) { return "2026-12-22T13:" + pad2(Math.floor(i / 60) % 60) + ":" + pad2(i % 60) + ".000Z"; }

function demoChain() {
  const raw = [];
  canonicalPresets().forEach(p => raw.push(buildFrame(evaluate({operating_mode: "DROPPED_TRAILER_DOCK", preset: p.id}), "preset-" + p.id, ts(raw.length))));
  const seq = newSequencer("GEN1_MANUAL");
  const steps = [
    [{operating_mode: "HITCHED_AT_DOCK"}, "LATCH_KINGPIN"],
    [{operating_mode: "HITCHED_AT_DOCK"}, "SEAT_HV_PLUG"],
    [{operating_mode: "HITCHED_AT_DOCK"}, "VERIFY_HVIL"],
    [{operating_mode: "HITCHED_AT_DOCK"}, "PRECHARGE"],
    [{operating_mode: "HITCHED_AT_DOCK"}, "ENABLE_TRACTION"],
    [{operating_mode: "ROAD_PROPEL_REGEN"}, null],
    [{operating_mode: "ROAD_PROPEL_REGEN", regen_request: true}, null],
    [{operating_mode: "ROAD_PROPEL_REGEN", regen_request: true}, "OPEN_HVIL"],
    [{operating_mode: "ROAD_PROPEL_REGEN"}, "RESET"],
    [{operating_mode: "HITCHED_AT_DOCK"}, "SEAT_HV_PLUG"],
    [{operating_mode: "DROPPED_TRAILER_DOCK", lateral_a_blown: true}, "RESET"],
    [{operating_mode: "DROPPED_TRAILER_DOCK", yard_island_flag: true, equalize_request: "to_powerpack"}, null],
    [{operating_mode: "DROPPED_TRAILER_DOCK", gland_moisture_ok: false}, null]
  ];
  steps.forEach(st => { if (st[1]) seqStep(seq, st[1]); raw.push(buildFrame(evaluate(st[0], seq), "step-" + String(raw.length).padStart(2, "0"), ts(raw.length))); });
  return buildChain(raw);
}

root.CONN = {LAMPS, CONTRACT, GENESIS, WINDOW_BAYS, SEQ_ORDER, SEQ_FAULTS, SEQ_STATES, ACTIONS, MODES,
  bayInputs, evaluateBay, canonicalPresets, stage1, stage2, newSequencer, seqStep, runSequence, hvilView,
  normalize, evaluate, buildFrame, canonical, sha256, frameHash, buildChain, verifyChain, validateFrame,
  formatSoc, demoChain, ts};
})(typeof globalThis !== "undefined" ? globalThis : this);
