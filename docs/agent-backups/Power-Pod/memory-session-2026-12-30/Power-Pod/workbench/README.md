# Power Pod Split-Mu Traction & DFW P&D Engineering Workbench

Christopher Olsen — Truck Electrification Network. Built Dec 21, 2026 (open-lane sprint).

## What it is
Engineering workbench for the gradual tandem hybrid: the diesel keeps rear drive axle 1, and two
snap-on compact wheel-end drive units (the Power Pods) bolt onto rear drive axle 2, one per wheel.
The Tesla Semi/Plaid torque-axle is a density analog only — no Tesla PO or badge is claimed.

Three parts:
1. Split-mu traction and yaw simulator (`power_pod_sim.py`, ported to JS in `pp_core.js`).
2. DFW P&D duty-cycle and cube/weight-tax break-even analyzer (`dfw_duty_cycle.py`).
3. Yard Software telemetry contract with a tamper-evident SHA-256 hash chain (`telemetry_schema.py`, `telemetry_schema.json`).

`power-pod-traction-workbench.html` is a standalone browser workbench (no server, no CDN, all CSS/JS inline) with three tabs:
Split-Mu Traction & Yaw Lab, DFW P&D & Cube/Weight Tax Calculator, Yard Software Telemetry Contract.

## Hard rules honored
- **No invented specs.** No Power Pod volts, amps, kW, kWh or pack capacity appears anywhere. The axle-2
  torque cap is an optional *Scenario input — no hardware spec claimed* (default: none, tire-grip limited).
  Diesel $/gal and all cube/weight tax inputs are scenario inputs with blank defaults.
- **SOC is a dash until logged.** `soc_pct` is `null` in every generated frame and displays as `—`.
  `hvil_ok` is also `null` in sim frames (a simulation is not a vehicle log).
- **Honest timing.** Inverter PWM: tens of kHz (switching, not a slip-update rate). Pod traction loop:
  4 ms (250 Hz), inverter response 2 ms. Air ABS: 20 Hz sampling cycle, 60 ms first-order valve lag
  (baseline air ABS / engine brake ~10–50 Hz). Integration step 1 ms.
- **US units only:** mph, ft, ft/s², lb, lb-ft, gal, mpg, mi.
- **MPG:** no published kit number. Uses the NREL Coca-Cola Eaton hybrid analog: +13.7% in-service,
  +22–30% city est, ~0–6% highway. DFW P&D 180–280 mi/day is treated as the city case.
- **Insurance:** the hash chain supports a trustworthy log; an insurance discount is only a path, and no
  product or percentage is claimed.

## Run
```bash
cd /workspace/christopher-olsen-projects/04-truck-electrification-network/power-pod-workbench

# Simulator (baseline Diesel + Air ABS vs Diesel + Power Pods)
python3 power_pod_sim.py --scenario split_mu_wet_ice --load light --speed-mph 45
python3 power_pod_sim.py --scenario split_mu_dry_ice --load light --speed-mph 45 --json --summary-only
python3 power_pod_sim.py --left dry --right snow --load loaded --speed-mph 30 --axle2-torque-cap-lbft 3000
python3 power_pod_sim.py --no-yaw-limit        # pure per-wheel slip control, no yaw limiter

# DFW duty cycle + cube/weight tax
python3 dfw_duty_cycle.py
python3 dfw_duty_cycle.py --daily-miles 230 --diesel-price <YOUR_$/gal> --payload-lost-lb <lb> --revenue-per-ton-mile <$> --json
python3 dfw_duty_cycle.py --csv /path/to/DFW-CARRIER-SUBSET.csv

# Telemetry
python3 telemetry_schema.py schema                         # rewrite telemetry_schema.json
python3 telemetry_schema.py generate --out run.jsonl       # chained frames from a sim run
python3 telemetry_schema.py verify run.jsonl               # exit 0 if chain intact

# Tests (pytest is the only non-stdlib dependency; node is optional for the JS parity test)
python3 -m pytest -v
node tools_parity_check.js                                 # JS port vs Python
```
Open `power-pod-traction-workbench.html` directly in any browser.

## Model notes (labeled assumptions, not hardware specs)
- Planar 3-DOF rigid tractor + trailer combination, 8 wheel ends; wheel spin dynamics on each.
- Pacejka Magic Formula longitudinal curves (C=1.65, E=0.60) with mu peaks dry 0.85, wet DFW 0.55,
  packed snow 0.28, black ice 0.12; lateral force from slip angle with friction-ellipse combination;
  locked wheels lose lateral grip.
- Tractor tare 18,000 lb; trailer empty 13,500 / light 20,000 / loaded 62,000 lb; 50% of trailer weight
  on the kingpin. Static axle-2 normal load: 4,618 lb per side (light), 9,592 lb per side (loaded).
- Baseline: per-wheel air ABS, dump above 0.20 slip, re-apply below 0.10, no yaw feedback, no vectoring.
- Pods: axle-2 PI slip control per wheel toward a target on the stable side of the peak, plus a
  friction-demand yaw-moment limiter that balances axle-2 left/right brake force as yaw develops.
  Axle 1 and the trailer keep the same air ABS in both configurations.
- Peak metrics are measured while speed is above 5 mph (slip ratio is ill-conditioned near standstill).

## Hash chain
`frame_hash = SHA-256(canonical(frame without frame_hash))`, and each frame carries the previous
`frame_hash` as `prev_hash` (genesis = 64 zeros). Canonical text sorts keys and writes every number with
6 decimals, so Python and the browser compute identical hashes. Any changed field, removed frame or
reordered frame breaks `verify_chain`.

## Files
- `power_pod_sim.py` — simulator + CLI
- `dfw_duty_cycle.py` — DFW analyzer + CLI
- `telemetry_schema.py`, `telemetry_schema.json` — contract, validator, chain builder/verifier, sample generator
- `pp_core.js` — JS port (inlined into power-pod-traction-workbench.html)
- `tools_parity_check.js` — node check that the JS port matches Python
- `test_workbench.py` — pytest suite
- `power-pod-traction-workbench.html` — standalone workbench
- `dfw_summary.json` — saved `dfw_duty_cycle.py --json` output
