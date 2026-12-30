// Checks the JS port in pp_core.js against Python outputs. Run: node tools_parity_check.js
// Compares full trajectories while speed > 5 mph (the range used for peak metrics) and all
// peak/summary metrics. Below 5 mph the slip ratio is ill-conditioned (wheel speeds chatter
// near lock), so tiny libm differences (tanh/sin) between Python and JS can shift the
// low-speed tail; stopping distance is therefore compared with a 1% tolerance.
const path = require("path"), cp = require("child_process");
const dir = __dirname;
require(path.join(dir, "pp_core.js"));
const PP = globalThis.PP;
let fails = 0, worst = 0;
function close(a, b, tol, what) {
  if (a === null && b === null) return;
  if (a === null || b === null || Math.abs(a - b) > tol * Math.max(1, Math.abs(b))) {
    console.log("MISMATCH", what, a, b); fails++;
  }
}
const cases = [["wet","ice","light",45],["dry","ice","light",45],["dry","snow","loaded",30],
               ["wet","wet","empty",60],["ice","ice","light",25],["dry","ice","loaded",65]];
const PEAKS = ["peak_slip_axle2_left","peak_slip_axle2_right","peak_slip_axle2","peak_slip_any_wheel",
               "peak_yaw_rate_deg_s","peak_yaw_moment_lbft"];
for (const [l, r, load, v] of cases) {
  const args = " --left " + l + " --right " + r + " --load " + load + " --speed-mph " + v;
  for (const cap of [null, 1500]) {
    const extra = cap === null ? "" : " --axle2-torque-cap-lbft " + cap;
    const py = JSON.parse(cp.execSync("python3 " + dir + "/power_pod_sim.py" + args + " --json" + extra, {maxBuffer: 1e9}).toString());
    const js = PP.runCompare(l, r, load, v, {record_every: 10, axle2_torque_cap_lbft: cap});
    for (const cfg of ["baseline", "pod"]) {
      for (const key of PEAKS) close(js[cfg].summary[key], py[cfg].summary[key], 1e-6, cfg + "." + key);
      close(js[cfg].summary.stopping_distance_ft, py[cfg].summary.stopping_distance_ft, 0.01, cfg + " stopping distance");
      const a = py[cfg].series, b = js[cfg].series;
      for (let i = 0; i < a.t.length && i < b.t.length; i++) {
        if (a.speed_mph[i] < 5) break;
        for (const key of Object.keys(a)) {
          const d = Math.abs(a[key][i] - b[key][i]) / Math.max(1, Math.abs(a[key][i]));
          worst = Math.max(worst, d);
          if (d > 1e-6) { console.log("MISMATCH", cfg, key, i, b[key][i], a[key][i]); fails++; }
        }
      }
    }
  }
}
for (const s of ["dry","wet","snow","ice"]) for (let k = 0; k <= 20; k++) {
  const code = "import sys; sys.path.insert(0,'" + dir + "'); import power_pod_sim as s; print(repr(s.mu_long(" + (k/20) + ", s.surface('" + s + "'))))";
  const pyv = parseFloat(cp.execSync("python3 -c \"" + code + "\"").toString());
  close(PP.muLong(k/20, PP.surface(s)), pyv, 1e-9, "mu " + s);
}
const jl = cp.execSync("python3 " + dir + "/telemetry_schema.py generate --scenario split_mu_dry_ice --every-ms 50").toString().trim().split("\n").map(JSON.parse);
const v = PP.verifyChain(jl);
if (!v.ok) { console.log("JS verify of python chain failed", v); fails++; }
const code2 = "import sys, json; sys.path.insert(0,'" + dir + "'); import telemetry_schema as t; fr=json.load(sys.stdin); print('\\n'.join(t.canonical_json({k:v for k,v in f.items() if k!='frame_hash'}) for f in fr))";
const cp_out = cp.execSync("python3 -c \"" + code2 + "\"", {input: JSON.stringify(jl)}).toString().split("\n");
jl.forEach((f, i) => { const b = Object.assign({}, f); delete b.frame_hash; if (PP.canonical(b) !== cp_out[i]) { console.log("canonical mismatch", i); fails++; } });
const tam = JSON.parse(JSON.stringify(jl)); tam[3].yaw_rate_deg_s += 0.5;
if (PP.verifyChain(tam).ok) { console.log("tamper not detected"); fails++; }
const res = PP.runCompare("wet", "ice", "light", 45, {record_every: 10});
const ch = PP.buildChain(PP.framesFromSim(res, "pod", 100));
if (!PP.verifyChain(ch).ok) { console.log("JS self chain failed"); fails++; }
if (ch.some(f => f.soc_pct !== null)) { console.log("soc not null"); fails++; }
if (PP.formatSoc(null) !== "\u2014") { console.log("formatSoc"); fails++; }
if (PP.sha256("abc") !== "ba7816bf8f01cfea414140de5dae2223b00361a396177a9cb410ff61f20015ad") { console.log("sha256 vector"); fails++; }
const pf = JSON.parse(cp.execSync("python3 " + dir + "/dfw_duty_cycle.py --json --diesel-price 3.5").toString());
const jf = PP.fuelSavings(230, 250, 6, 3.5, "all");
for (const b of Object.keys(pf.fuel.bands)) for (const s of ["low","high"])
  close(jf.bands[b][s].usd_saved_per_year, pf.fuel.bands[b][s].usd_saved_per_year, 1e-9, "fuel " + b + s);
const t1 = PP.cubeWeightTax(30, {daily_miles: 230, payload_lost_lb: 1500, revenue_per_ton_mile: 0.2, loads_per_day: 1});
if (t1.verdict_code !== "energy_trailer") { console.log("tax verdict"); fails++; }
console.log(fails ? "PARITY FAILED: " + fails : "PARITY OK (" + cases.length + " sim cases x uncapped/capped, worst rel diff above 5 mph " + worst.toExponential(2) + "; tire curves, hash chain, fuel)");
process.exit(fails ? 1 : 0);
