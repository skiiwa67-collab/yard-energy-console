# Power Pod <-> Strip Electrical Connection Protocol Simulator

Draft for **Strip Electrical engineering review** before it goes to Chris and Eve.
Open **`power-pod-strip-connection-sim.html`** straight from `file://` in any browser. It is standalone: all CSS and JS are inline, with no external src/href/fetch, and SHA-256 is pure JS so it works without a secure context.
No file here is named `index.html` (Chris uses that name for his webspace).

## What it models (4 stages)
1. **Dock pad -> shoe -> cassette** (`bay-telemetry/v1`). Every bay is evaluated by Strip Electrical's own logic, mirrored byte-for-byte in `plant_sim/bay62_state.py` (sha256 `4f225f7d...21114`, identical to `/workspace/strip-electrical-plant-sim/plant_sim/bay62_state.py` and the `plant-sim-2026-12-21` backup). The originals were not modified. `plant_sim/analogs.py` and `plant_sim/__init__.py` are copied alongside it because the module imports them. `bay62_state.py` at the folder root is the same byte-identical copy.
   Priority is FAULT > WORN > CONDUCTING > IDLE. The 10 canonical Bay-62 cases are one-click presets.
2. **In-tube jumper & trailer junction** (`strip_ext`): gland moisture, 14/17/19 in telescope (Jost PUBLISHED ANALOG), crank-walk service loop, trailer junction, island. `steel_leg_bus` is always false.
3. **Trailer modules <-> tractor / Power Pod**: modes DROPPED_TRAILER_DOCK (Gen 1 money case, hitch hop capped open), HITCHED_AT_DOCK, ROAD_PROPEL_REGEN (road regen is not dock charge). Gen 1 manual hitch-hop + HVIL sequencer:
   `UNCOUPLED_SAFE -> KINGPIN_LATCHED -> HV_PLUG_SEATED -> HVIL_CONTINUITY_OK -> PRECHARGE_COMPLETE -> TRACTION_READY`, plus the faults `HVIL_OPEN_TRIP`, `SEQUENCE_VIOLATION` and `PLUG_REMOVED_HOT_FAULT`.
   Gen 2 auto-mate is badged FUTURE CONCEPT (NOT GEN 1) and goes through the same HVIL step.
4. **Combined Yard frame**: Strip's `bay-telemetry/v1` keys + `run` wrapper + `strip_ext` + Power Pod fields (`fleet_class`, `hvil_ok`, `hitch_hop_state`, `operating_mode`, `generation`, `regen_active`, `axle2_enable`, `soc_pct: null`), chained with SHA-256. It uses the same canonical JSON as `power-pod-workbench/telemetry_schema.py`: sorted keys and numbers written with 6 decimals.

## Files
- `power-pod-strip-connection-sim.html`: the interactive simulator (3 tabs: Protocol & Interlock, Multi-Bay Apron 60-66 & Fault Isolation, Yard Telemetry & Audit Chain with Tamper Test, copy and download .jsonl, embedded schema)
- `power-pod-strip-connection-sim.template.html`: build template with `/*__CONN_CORE__*/` and `/*__SCHEMA__*/` slots (source for the HTML)
- `connection_protocol.py`: engine + CLI
- `connection_telemetry_schema.json`: draft-07 schema
- `conn_core.js`: JS port (inlined into the HTML)
- `tools_parity_check.js`: Node JS-vs-Python parity checker
- `test_connection_sim.py`: pytest suite
- `bay62_state.py`, `plant_sim/`: mirrored Strip files

## Run & verify
```
python3 connection_protocol.py --preset all
python3 connection_protocol.py --preset healthy --mode ROAD_PROPEL_REGEN --sequence LATCH_KINGPIN,SEAT_HV_PLUG,VERIFY_HVIL,PRECHARGE,ENABLE_TRACTION --regen --json
python3 connection_protocol.py --chain
python3 -m pytest -v            # or /workspace/.pp-venv/bin/python -m pytest -v
node tools_parity_check.js
```
Rebuild the HTML after editing the template or core:
`python3 -c "t=open('power-pod-strip-connection-sim.template.html').read();open('power-pod-strip-connection-sim.html','w').write(t.replace('/*__CONN_CORE__*/',open('conn_core.js').read()).replace('/*__SCHEMA__*/',open('connection_telemetry_schema.json').read()))"`

## Guardrails
No invented pad volts, amps, AWG, spacing, cassette length, price or kWh. Scenario numbers are TEST STAND-IN / SPEC PARAM. Published references are PUBLISHED ANALOG. 201 doors / 22 MWh are EST. Pad current is NOT Megacharger 1100 A. The steel leg is NOT the bus. Ice is weather, not a lamp. Island is a yard verb, not a pad lamp. Road regen != dock charge. SOC shows as a dash until logged. US units. No Tesla PO.

## Modeling choices for Strip to confirm
- Lateral zones are a TEST STAND-IN layout: zone A = doors 1-100, zone B = doors 101-201, so the Bays 60-66 window sits in zone A.
- A blown lateral leaves the cassette lamp as it is and sets `effective_watts_may_flow=false` plus `strip_ext.lateral_zone_ok=false`. The bay is drawn with a red X.
- Island blocks only `to_powerpack` backfeed. `to_trailer` equalize is still allowed.
- Skin PV reaches the modules when the trailer is present and the trailer junction is healthy. It does not depend on the gland or the pad lamp.
- The 201-door run rollup assumes every other door is loaded and healthy. On ROAD_PROPEL_REGEN, Bay 62 is forced to no gear (IDLE).
- In DROPPED_TRAILER_DOCK the frame reports `hitch_hop_state = HVIL_CAPPED_OPEN` and `hvil_ok = false`.
- The combined frame's `skin_pv_to_modules_kw` uses the Stage 2 junction check, so it is 0 if the trailer junction is faulted. Strip's own `evaluate_bay` value ignores junction health.
