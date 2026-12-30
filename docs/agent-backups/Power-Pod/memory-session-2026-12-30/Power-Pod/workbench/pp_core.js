/* Power Pod workbench core: JS port of power_pod_sim.py, dfw_duty_cycle.py and
   telemetry_schema.py. Pure functions, no DOM. Works in browser and node. */
(function (root) {
"use strict";
const G = 32.174, MPH_TO_FTS = 1.4666667, DT = 0.001;
const STOP_FTS = 1.0 * MPH_TO_FTS;
const DEG = Math.PI / 180;
const PC = 1.65, PE = 0.60;
const SURFACES = {
  dry:  {label: "Dry asphalt",     mu_peak: 0.85, slip_peak: 0.15},
  wet:  {label: "Wet DFW asphalt", mu_peak: 0.55, slip_peak: 0.12},
  snow: {label: "Packed snow",     mu_peak: 0.28, slip_peak: 0.10},
  ice:  {label: "Black ice",       mu_peak: 0.12, slip_peak: 0.06},
};
function magic(x, B, C, E, D) {
  const bx = B * x;
  return D * Math.sin(C * Math.atan(bx - E * (bx - Math.atan(bx))));
}
function bForPeak(slipPeak, C, E) {
  const target = Math.tan(Math.PI / (2 * C));
  let lo = 0, hi = 1;
  while (hi - E * (hi - Math.atan(hi)) < target) hi *= 2;
  for (let i = 0; i < 200; i++) {
    const mid = 0.5 * (lo + hi);
    if (mid - E * (mid - Math.atan(mid)) < target) lo = mid; else hi = mid;
  }
  return 0.5 * (lo + hi) / slipPeak;
}
function surface(name) {
  const s = SURFACES[name];
  if (!s) throw new Error("unknown surface " + name);
  return {key: name, label: s.label, mu_peak: s.mu_peak, slip_peak: s.slip_peak,
          B: bForPeak(s.slip_peak, PC, PE), c_alpha: 5.5 + 4.0 * s.mu_peak};
}
function muLong(slip, sf) { return magic(slip, sf.B, PC, PE, sf.mu_peak); }

const GEOM = {wheel_radius_ft: 1.64, dual_inertia: 20.0, steer_inertia: 12.0, tandem_spacing_ft: 4.33,
  half_track_drive_ft: 3.04, half_track_steer_ft: 3.33, tractor_wb_ft: 19.0, fifth_wheel_ahead_tandem_ft: 1.0,
  trailer_wb_ft: 38.0, trailer_spread_ft: 4.0, trailer_cg_frac: 0.55, tractor_cg_behind_steer_ft: 9.0};
const TRACTOR_LB = 18000.0, KINGPIN_SHARE = 0.50;
const LOADS = {
  empty:  {label: "Empty trailer",  trailer_lb: 13500.0, h_cg_ft: 4.0},
  light:  {label: "Light trailer",  trailer_lb: 20000.0, h_cg_ft: 4.5},
  loaded: {label: "Loaded trailer", trailer_lb: 62000.0, h_cg_ft: 6.0},
};
const WHEEL_NAMES = ["steer_L","steer_R","axle1_L","axle1_R","axle2_L","axle2_R","trailer_L","trailer_R"];

function staticLoads(load) {
  const tr = LOADS[load].trailer_lb, kp = KINGPIN_SHARE * tr;
  const steer = 0.50 * TRACTOR_LB + kp * GEOM.fifth_wheel_ahead_tandem_ft / GEOM.tractor_wb_ft;
  const tandem = TRACTOR_LB + kp - steer;
  return {load, label: LOADS[load].label, combo_lb: TRACTOR_LB + tr, steer_axle_lb: steer,
    diesel_axle1_lb: tandem / 2, pod_axle2_lb: tandem / 2, trailer_tandems_lb: tr - kp,
    axle2_left_lb: tandem / 4, axle2_right_lb: tandem / 4};
}
function buildVehicle(load) {
  const st = staticLoads(load), g = GEOM;
  const a1 = -g.tractor_wb_ft + g.tandem_spacing_ft / 2, a2 = -g.tractor_wb_ft - g.tandem_spacing_ft / 2;
  const kp = -g.tractor_wb_ft + g.fifth_wheel_ahead_tandem_ft, tt = kp - g.trailer_wb_ft;
  const hd = g.half_track_drive_ft, hs = g.half_track_steer_ft;
  const raw = [
    [0.0, hs, st.steer_axle_lb / 2, g.steer_inertia], [0.0, -hs, st.steer_axle_lb / 2, g.steer_inertia],
    [a1, hd, st.diesel_axle1_lb / 2, g.dual_inertia], [a1, -hd, st.diesel_axle1_lb / 2, g.dual_inertia],
    [a2, hd, st.pod_axle2_lb / 2, g.dual_inertia], [a2, -hd, st.pod_axle2_lb / 2, g.dual_inertia],
    [tt, hd, st.trailer_tandems_lb / 2, g.dual_inertia * 2], [tt, -hd, st.trailer_tandems_lb / 2, g.dual_inertia * 2]];
  const x_tr = -g.tractor_cg_behind_steer_ft, x_tl = kp - g.trailer_cg_frac * g.trailer_wb_ft;
  const x_cg = (TRACTOR_LB * x_tr + LOADS[load].trailer_lb * x_tl) / st.combo_lb;
  const m_tr = TRACTOR_LB / G, m_tl = LOADS[load].trailer_lb / G;
  const iz = m_tr * (49 + (x_tr - x_cg) ** 2) + m_tl * (196 + (x_tl - x_cg) ** 2);
  const wheels = raw.map((w, i) => ({name: WHEEL_NAMES[i], x: w[0] - x_cg, y: w[1], fz0: w[2], iw: w[3]}));
  return {m: st.combo_lb / G, iz, h: LOADS[load].h_cg_ft, wheels, static: st};
}

const ABS_PERIOD = 1 / 20, ABS_LAG = 0.060, ABS_DUMP_SLIP = 0.20, ABS_APPLY_SLIP = 0.10;
const AIR_APPLY_RATE = 10.0, AIR_DUMP_RATE = 25.0;
const POD_PERIOD = 0.004, POD_LAG = 0.002, POD_KP = 8.0, POD_KI = 120.0;
const BRAKE_GAIN = 1.30, ROLL_RESIST = 0.007;

class AirABS {
  constructor() { this.mode = "apply"; this.cmd = 0; this.p = 0; this.next_t = 0; }
  update(t, slip, dt, demand) {
    if (t >= this.next_t - 1e-12) {
      this.next_t += ABS_PERIOD;
      if (slip > ABS_DUMP_SLIP) this.mode = "dump";
      else if (slip < ABS_APPLY_SLIP) this.mode = "apply";
      else this.mode = "hold";
    }
    if (demand <= 0) this.cmd = 0;
    else if (this.mode === "apply") this.cmd = Math.min(demand, this.cmd + AIR_APPLY_RATE * dt);
    else if (this.mode === "dump") this.cmd = Math.max(0, this.cmd - AIR_DUMP_RATE * dt);
    this.p += (this.cmd - this.p) * dt / ABS_LAG;
    return this.p;
  }
}
class PodWheel {
  constructor() { this.integ = 0; this.cmd = 0; this.tq = 0; this.next_t = 0; this.limit = null; }
  update(t, slip, dt, t_ref, t_cap, target, active) {
    if (!active) { this.cmd = 0; this.integ = 0; }
    else if (t >= this.next_t - 1e-12) {
      this.next_t += POD_PERIOD;
      const err = target - slip;
      this.integ += POD_KI * t_ref * err * POD_PERIOD;
      this.integ = Math.min(Math.max(this.integ, 0), t_cap);
      this.cmd = Math.min(Math.max(this.integ + POD_KP * t_ref * err, 0), t_cap);
      if (this.limit !== null) { this.cmd = Math.min(this.cmd, this.limit); this.integ = Math.min(this.integ, this.limit); }
    }
    this.tq += (this.cmd - this.tq) * dt / POD_LAG;
    return this.tq;
  }
}
const SERIES_KEYS = ["t","speed_mph","accel_ft_s2","yaw_rate_deg_s","heading_deg","lateral_offset_ft",
  "axle2_left_slip","axle2_right_slip","axle2_left_torque_lbft","axle2_right_torque_lbft"];
const sum = a => { let s = 0; for (const x of a) s += x; return s; };

function simulate(config, left, right, load, speed_mph, opts) {
  opts = opts || {};
  const cap_in = (opts.axle2_torque_cap_lbft === undefined) ? null : opts.axle2_torque_cap_lbft;
  const t_max_s = opts.t_max_s || 40.0, record_every = opts.record_every || 10;
  const yaw_limit = opts.yaw_limit === undefined ? true : opts.yaw_limit;
  const driver_demand = 1.0;
  const sl = surface(left), sr = surface(right);
  const veh = buildVehicle(load), W = veh.wheels, n = W.length, R = GEOM.wheel_radius_ft;
  const m = veh.m, iz = veh.iz, h = veh.h;
  const surf = W.map(w => w.y > 0 ? sl : sr);
  const tb_max = W.map(w => BRAKE_GAIN * SURFACES.dry.mu_peak * w.fz0 * R);
  let u = speed_mph * MPH_TO_FTS, v = 0, r = 0, psi = 0, X = 0, Y = 0;
  const om = new Array(n).fill(u / R);
  const air = W.map(() => new AirABS());
  const pods = [new PodWheel(), new PodWheel()];
  const fz = W.map(w => w.fz0);
  const total_w = sum(W.map(w => w.fz0));
  const sxx = sum(W.map(w => w.fz0 * w.x * w.x)), sx = sum(W.map(w => w.fz0 * w.x));
  const ser = {}; SERIES_KEYS.forEach(k => ser[k] = []);
  const peak_slip = new Array(n).fill(0);
  let peak_yaw = 0, peak_mz = 0, peak_lat = 0, ax_prev = 0, t = 0, dist = 0, stop_t = null, regen = 0;
  const split = Math.abs(sl.mu_peak - sr.mu_peak) > 1e-9;
  const steps = Math.round(t_max_s / DT);
  for (let k = 0; k <= steps; k++) {
    const grad = (-(m * ax_prev * h) - sx) / sxx;
    for (let i = 0; i < n; i++) fz[i] = Math.max(0.05 * W[i].fz0, W[i].fz0 * (1 + grad * W[i].x));
    const Fx = new Array(n), Fy = new Array(n), slip = new Array(n);
    for (let i = 0; i < n; i++) {
      const w = W[i], vx = u - r * w.y, vy = v + r * w.x, vref = Math.max(Math.abs(vx), 3);
      const s = (vx - om[i] * R) / vref;
      slip[i] = s;
      const sf = surf[i], mux = muLong(s, sf);
      Fx[i] = -mux * fz[i];
      const alpha = Math.atan2(vy, Math.max(Math.abs(vx), 3)), mp = 0.95 * sf.mu_peak;
      const muy = mp * Math.tanh(sf.c_alpha * alpha / mp);
      const frac = Math.min(1, Math.abs(mux) / sf.mu_peak);
      const lat = Math.sqrt(Math.max(0, 1 - frac * frac));
      const lock = Math.min(1, Math.max(0, (Math.abs(s) - 0.30) / 0.70));
      Fy[i] = -muy * fz[i] * lat * (1 - 0.85 * lock);
    }
    let mz = 0; for (let i = 0; i < n; i++) mz += W[i].x * Fy[i] - W[i].y * Fx[i];
    const f_roll = u > 0.1 ? ROLL_RESIST * total_w : 0;
    const ax = (sum(Fx) - f_roll) / m + v * r, ay = sum(Fy) / m - u * r;
    const r_new = r + (mz / iz) * DT, v_new = v + ay * DT, u_new = Math.max(0, u + ax * DT);
    const Tb = new Array(n).fill(0);
    for (let i = 0; i < n; i++) {
      const vx = u - r * W[i].y, active = vx > 1.5;
      if (config === "pod" && (i === 4 || i === 5)) {
        const j = i - 4;
        const grip = 1.10 * surf[i].mu_peak * fz[i] * R;
        const cap = cap_in === null ? grip : Math.min(grip, cap_in);
        const t_ref = surf[i].mu_peak * fz[i] * R;
        const target = Math.min(0.9 * surf[i].slip_peak + 0.02, 0.14);
        Tb[i] = pods[j].update(t, slip[i], DT, t_ref, cap, target, active && driver_demand > 0) * driver_demand;
      } else {
        const p = air[i].update(t, slip[i], DT, active ? driver_demand : 0);
        Tb[i] = p * tb_max[i];
      }
    }
    if (config === "pod") {
      if (yaw_limit && split) {
        let hi, lo;
        if (sl.mu_peak > sr.mu_peak) { hi = 4; lo = 5; } else { hi = 5; lo = 4; }
        const yaw_dev = Math.min(1, Math.abs(r) / (1.5 * DEG) + Math.abs(psi) / (2.0 * DEG));
        const allowed = 1 + 3 * (1 - yaw_dev);
        pods[hi - 4].limit = (Math.abs(Fx[lo]) * allowed + 50) * R;
      }
      regen += (Tb[4] * Math.max(om[4], 0) + Tb[5] * Math.max(om[5], 0)) * DT;
    }
    for (let i = 0; i < n; i++) {
      const wd = (-Tb[i] - Fx[i] * R) / W[i].iw;
      om[i] = Math.max(0, om[i] + wd * DT);
      if (u_new <= 0) om[i] = 0;
    }
    if (k % record_every === 0 || u_new <= STOP_FTS) {
      const vals = [t, u / MPH_TO_FTS, ax, r / DEG, psi / DEG, Y, slip[4], slip[5], Tb[4], Tb[5]];
      SERIES_KEYS.forEach((key, q) => ser[key].push(vals[q]));
    }
    if (u > 5 * MPH_TO_FTS) {
      for (let i = 0; i < n; i++) peak_slip[i] = Math.max(peak_slip[i], Math.abs(slip[i]));
      peak_yaw = Math.max(peak_yaw, Math.abs(r / DEG));
      peak_mz = Math.max(peak_mz, Math.abs(mz));
    }
    peak_lat = Math.max(peak_lat, Math.abs(Y));
    psi += r_new * DT;
    X += (u_new * Math.cos(psi) - v_new * Math.sin(psi)) * DT;
    Y += (u_new * Math.sin(psi) + v_new * Math.cos(psi)) * DT;
    dist += u * DT;
    u = u_new; v = v_new; r = r_new;
    ax_prev = ax;
    t += DT;
    if (u <= STOP_FTS) { stop_t = t; break; }
  }
  const summ = {config, stopped: stop_t !== null, stop_time_s: stop_t, stopping_distance_ft: dist,
    peak_slip_axle2_left: peak_slip[4], peak_slip_axle2_right: peak_slip[5],
    peak_slip_axle2: Math.max(peak_slip[4], peak_slip[5]), peak_slip_any_wheel: Math.max(...peak_slip),
    peak_yaw_rate_deg_s: peak_yaw, peak_yaw_moment_lbft: peak_mz, final_heading_deg: psi / DEG,
    peak_lateral_offset_ft: peak_lat, mean_decel_ft_s2: stop_t ? speed_mph * MPH_TO_FTS / stop_t : null};
  if (config === "pod") summ.axle2_brake_energy_ft_lb = regen;
  return {summary: summ, series: ser};
}
function runCompare(left, right, load, speed_mph, opts) {
  opts = opts || {};
  const out = {baseline: simulate("baseline", left, right, load, speed_mph, opts),
               pod: simulate("pod", left, right, load, speed_mph, opts)};
  const b = out.baseline.summary, p = out.pod.summary;
  const red = key => !b[key] ? null : 100 * (b[key] - p[key]) / b[key];
  return {surface_left: surface(left).label, surface_right: surface(right).label, load, speed_mph,
    axle2_torque_cap_lbft: opts.axle2_torque_cap_lbft === undefined ? null : opts.axle2_torque_cap_lbft,
    static_loads_lb: staticLoads(load), baseline: out.baseline, pod: out.pod,
    comparison: {peak_slip_axle2_reduction_pct: red("peak_slip_axle2"),
                 peak_yaw_rate_reduction_pct: red("peak_yaw_rate_deg_s"),
                 stopping_distance_change_ft: p.stopping_distance_ft - b.stopping_distance_ft},
    soc_pct: null, soc_display: "\u2014"};
}

/* ---------------- DFW duty cycle ---------------- */
const BANDS = {
  in_service: {label: "In-service fleet (+13.7%)", low: 0.137, high: 0.137},
  city:       {label: "City cycle est (+22% to +30%)", low: 0.22, high: 0.30},
  highway:    {label: "Highway (~0% to 6%)", low: 0.0, high: 0.06},
};
function fuelSavings(daily_miles, working_days, baseline_mpg, price, band) {
  const gal_day = daily_miles / baseline_mpg;
  const keys = band === "all" ? Object.keys(BANDS) : [band];
  const res = {};
  for (const k of keys) {
    const b = BANDS[k], entry = {label: b.label};
    for (const side of ["low", "high"]) {
      const imp = b[side], mpg_h = baseline_mpg * (1 + imp), gal_h = daily_miles / mpg_h, saved = gal_day - gal_h;
      const d = {improvement_pct: imp * 100, hybrid_mpg_est: mpg_h, diesel_gal_per_day: gal_h,
                 gal_saved_per_day: saved, gal_saved_per_year: saved * working_days};
      if (price !== null && price !== undefined) { d.usd_saved_per_day = saved * price; d.usd_saved_per_year = saved * working_days * price; }
      entry[side] = d;
    }
    res[k] = entry;
  }
  return {baseline_gal_per_day: gal_day, baseline_gal_per_year: gal_day * working_days, bands: res};
}
function cubeWeightTax(sav, inp) {
  const terms = {};
  const dm = inp.daily_miles;
  if (inp.payload_lost_lb != null && inp.revenue_per_ton_mile != null)
    terms.weight = inp.payload_lost_lb / 2000 * inp.revenue_per_ton_mile * dm;
  if (inp.penalty_per_load_usd != null) terms.load = inp.penalty_per_load_usd * inp.loads_per_day;
  if (inp.cube_lost_pct != null && inp.revenue_per_load_usd != null)
    terms.cube = inp.cube_lost_pct / 100 * inp.revenue_per_load_usd * inp.loads_per_day;
  const missing = [];
  if (sav == null) missing.push("daily fuel savings $ (enter diesel $/gal)");
  if (!Object.keys(terms).length) missing.push("cube/weight tax inputs");
  if (inp.payload_lost_lb != null && inp.revenue_per_ton_mile == null && inp.penalty_per_load_usd == null)
    missing.push("revenue per ton-mile");
  if (missing.length) return {verdict_code: "insufficient_input", verdict: "Scenario input needed: " + missing.join("; "),
                              penalty_usd_per_day: Object.keys(terms).length ? sum(Object.values(terms)) : null, margin_usd_per_day: null};
  const pen = sum(Object.values(terms)), margin = sav - pen;
  const o = {penalty_usd_per_day: pen, margin_usd_per_day: margin};
  if (margin >= 0) { o.verdict_code = "trip_packs"; o.verdict = "Trip packs Soft-PASS on this lane (fuel savings cover the cube/weight tax)"; }
  else { o.verdict_code = "energy_trailer"; o.verdict = "Use dedicated energy trailer (cube/weight tax exceeds fuel savings)"; }
  if (inp.revenue_per_ton_mile && dm > 0) {
    const other = pen - (terms.weight || 0);
    o.breakeven_payload_lost_lb = Math.max(0, (sav - other) / (inp.revenue_per_ton_mile * dm) * 2000);
  }
  return o;
}

/* ---------------- telemetry hash chain ---------------- */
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
const GENESIS = "0".repeat(64);
function frameHash(f) { const b = {}; for (const k in f) if (k !== "frame_hash") b[k] = f[k]; return sha256(canonical(b)); }
function buildChain(frames) {
  let prev = GENESIS; const out = [];
  for (const fr of frames) {
    const f = JSON.parse(JSON.stringify(fr)); delete f.frame_hash; f.prev_hash = prev;
    f.frame_hash = frameHash(f); prev = f.frame_hash; out.push(f);
  }
  return out;
}
function verifyChain(frames) {
  let prev = GENESIS;
  for (let i = 0; i < frames.length; i++) {
    const f = frames[i];
    if (f.prev_hash !== prev) return {ok: false, bad_index: i, reason: "prev_hash mismatch"};
    if (frameHash(f) !== f.frame_hash) return {ok: false, bad_index: i, reason: "frame_hash mismatch (content altered)"};
    prev = f.frame_hash;
  }
  return {ok: true, bad_index: null, checked: frames.length, head_hash: prev};
}
function formatSoc(s) { return (s === null || s === undefined) ? "\u2014" : s.toFixed(1) + "%"; }
function pad(n, w) { return String(n).padStart(w, "0"); }
function framesFromSim(res, config, everyMs) {
  config = config || "pod";
  const ser = res[config].series;
  const stride = Math.max(1, Math.round((everyMs || 100) / 10));
  const loop = config === "pod" ? 250 : 20;
  const muOf = lbl => { for (const k in SURFACES) if (SURFACES[k].label === lbl) return SURFACES[k].mu_peak; return null; };
  const out = [];
  for (let i = 0; i < ser.t.length; i += stride) {
    const ms = Math.round(ser.t[i] * 1000);
    const tl = ser.axle2_left_torque_lbft[i], tr = ser.axle2_right_torque_lbft[i];
    out.push({
      event_id: "SIM-UNIT-01-" + config + "-" + pad(out.length, 5),
      timestamp_utc: "2026-12-21T00:" + pad(Math.floor(ms / 60000), 2) + ":" + pad(Math.floor(ms / 1000) % 60, 2) + "." + pad(ms % 1000, 3) + "Z",
      unit_id: "SIM-UNIT-01", fleet_class: "diesel_pod",
      axle2_left_torque_lbft: -tl, axle2_right_torque_lbft: -tr,
      axle2_left_slip_ratio: ser.axle2_left_slip[i], axle2_right_slip_ratio: ser.axle2_right_slip[i],
      yaw_rate_deg_s: ser.yaw_rate_deg_s[i], control_loop_hz: loop,
      surface_mu_est_left: muOf(res.surface_left), surface_mu_est_right: muOf(res.surface_right),
      soc_pct: null, hvil_ok: null, regen_active: config === "pod" && (tl > 0 || tr > 0),
      source: "SIM power_pod_sim.py (" + config + ") - not a vehicle log"});
  }
  return out;
}

root.PP = {SURFACES, LOADS, surface, muLong, staticLoads, simulate, runCompare, BANDS, fuelSavings,
  cubeWeightTax, canonical, sha256, buildChain, verifyChain, frameHash, formatSoc, framesFromSim};
})(typeof globalThis !== "undefined" ? globalThis : this);
