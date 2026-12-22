# REPORT: DFW Node Warehouse Plant & Bay-62 Parametric Power-Flow Tool
Strip Electrical, Open-Lane Sprint, Dec 21, 2026 (CT). Folder: `/workspace/strip-electrical-plant-sim/`.

## What it is
A parametric Python tool for the DFW Node (Estes Loop 820, Fort Worth) warehouse plant and the Gen 1 landing-gear pad. It covers:
- the DC cassette-bus / lateral envelope (voltage drop, I2R loss, max bays per lateral by drop or ampacity),
- a Fort Worth 32.8 deg N clear-sky solar model feeding rooftop PV and trailer-skin PV,
- 480 VAC 3-phase wall-pack lighting,
- a 24 h bidirectional powerpack equalization balance,
- the Bay-62 First-Believer cassette state machine and telemetry contract for Yard Software.

The core uses only the Python standard library (NumPy is used only by `eval_solvers.py`). Outputs use US units (ft, sq ft, in, deg F, kW, kWh, MWh, VDC, VAC, A, ohm/kft).

## Spec discipline
- `plant_sim/analogs.py` holds only published analogs and EST values, each labeled: Powerpack 2 4HR 960 VDC max / 66 A / 55 kW; Megapack 960 VDC; Megapack 2 / 2 XL <1230 VDC; 480 VAC 3-phase site interconnect (not the pad); CARB Semi-class 822 / 548 kWh; Megacharger/Basecharger 180-1000 VDC (pad current is NOT Megacharger 1100 A); rooftop PV 1000/1500 VDC (typical, not this roof); Jost 10x10 and 12x12 in feet; Jost travel 14 / 17 / 19 in; 201 doors EST; 22.0 MWh EST.
- Every unmeasured pad item is `SPEC_REQUIRED` with value `None`: pad volts, pad amps / fault current, cassette length, gear-line offsets (53 and pup), frame-width tape, SKU price, service-life cycles, lateral spacing / conductor size, band width, round shoe diameter.
- Every scenario number that is not an analog is labeled `TEST STAND-IN / SPEC PARAM`. Sweeps are labeled `PARAMETRIC SWEEP -- NOT A LOCKED SPEC`.
- The spec-guard test parses `analogs.py` and fails on any numeric literal outside the allowed analog/EST/geometry list or any pad-V/A/AWG/spacing/price constant name.

## Files
| Path | Purpose |
|---|---|
| `cli.py` | CLI: `bay62-check`, `lateral-sweep`, `day-sim --season summer|winter [--hourly] [--json]`, `analogs` |
| `plant_sim/analogs.py` | Labeled constants, SPEC-pending table, `LateralSpecInputs` |
| `plant_sim/dc_lateral.py` | DC lateral envelope solver + sensitivity sweep |
| `plant_sim/pv_and_wallpacks.py` | Solar geometry, clear sky, plane-of-array, rooftop and trailer-skin PV, wall packs |
| `plant_sim/equalize.py` | 24 h bidirectional equalization and energy balance |
| `plant_sim/bay62_state.py` | Bay-62 state machine, telemetry contract, isolation check, 8-item tape checklist |
| `plant_sim/scenarios.py` | Sample Fort Worth scenarios (stand-ins listed in `SAMPLE`) |
| `eval_solvers.py`, `SOLVER-EVAL.md`, `eval_logs/` | pandapower vs PyPSA evaluation |
| `tests/test_plant_sim.py` | 31 automated tests |
| `sample_outputs/` | Captured CLI outputs and pytest log |
| `MANIFEST-2026-12-21.md` | R-PARTIAL-HEADSUP manifest (new files only) |

## Solver evaluation verdict (details in SOLVER-EVAL.md)
- pandapower 3.5.6 and PyPSA 1.4.0 both installed in the local venv (2.32 s and 5.06 s) and both ran the benchmark. PyPSA pulled pandas 3.1.2, which breaks pandapower DC buses; pinned pandas 2.3.3 in the venv.
- Import: pandapower 2.65 s, PyPSA 1.73 s, numpy 0.17 s.
- 480 VAC AC load flow: both match the NumPy reference to 0.0 pu. Median solve pandapower ~141-142 ms, PyPSA ~314-316 ms, NumPy ~0.07 ms.
- DC pad-bus: both give the linearized answer (match NumPy linear to 0.0 pu) and report DC losses as 0. Median pandapower `rundcpp` 166-350 ms, PyPSA `lpf` 367-392 ms, NumPy nonlinear 0.5 ms.
- Recommendation: keep the pure-Python/NumPy core as the shipped engine; use pandapower for 480 VAC plant cross-checks and scale-up; use PyPSA for multi-day dispatch optimization.

## Tests
`.venv/bin/python -m pytest -v tests`: **31 passed, 0 failed**. `python3 -m unittest discover -s tests`: **31 tests, OK**.
Coverage: DC drop / I2R vs hand closed form (round trip and one way), envelope limits, 3-phase wall-pack current, solar geometry (summer > winter, zero at night, symmetry about solar noon, solstice declination, sunrise sanity), 24 h conservation (|in - out - dStored| < 1e-6) for summer, winter and a stressed winter, SOC bounds and power limits, AC drop never charges fleet, Bay-62 interlocks (cocked, seam, flooded, worn, fault, isolation, skin PV with pad IDLE), 8-item checklist, spec guard.

## Model notes and assumptions
- Lateral model: end-fed span, bay k at k pitches from the feed, segment resistance = ohm/kft x pitch / 1000 (x2 round trip). Closed form V_drop = I r N(N+1)/2, loss = I^2 r N(N+1)(2N+1)/6, cross-checked against nodal summation.
- Solar: declination (Cooper), equation of time, longitude correction to Central standard meridian, Kasten-Young air mass, Hottel clear-sky transmittance, isotropic sky on the plane of array. Clear-sky EST, not measured; clock times are US Central standard time.
- PV: STC 1 kW per 10.764 sq ft x module efficiency, system derate, NOCT cell-temperature model with deg F inputs. Trailer sides use a stand-in 0.5 x roof plane-of-array.
- Equalize dispatch (heuristic, documented in `equalize.py`): PV serves wall packs, then charges the bank, then loaded trailers; bank then AC drop serve wall packs; bank charges loaded trailers below target through the pad; trailers above target backfeed the bank; skin PV charges its own trailer modules even with the pad IDLE. Warehouse AC drop serves building lighting only and never charges the fleet.
- Bank: 22.0 MWh EST. Unit count = ceil(22,000 / 210 kWh) = 105, where 210 kWh per unit is a TEST STAND-IN (unit kWh is not in the analog list). Power limit = 105 x 55 kW = 5,775 kW.
- Sample stand-ins: roof 150,000 sq ft at 20 % module efficiency, derate 0.85; 201 x 100 W wall packs PF 0.95; 40 loaded bays; 30 idle trailers with skin PV; 25 kW per-bay pad limit; trailer pack 548 kWh (CARB analog) from SOC 0.40 to target 0.80; trailer skin 430 sq ft roof + 860 sq ft sides at 18 %; ambient summer 99/76 deg F, winter 57/36 deg F day/night.

## Verified sample output: lateral sweep
```
DC CASSETTE-BUS / LATERAL ENVELOPE -- PARAMETRIC, NOT A LOCKED SPEC
Base inputs (TEST STAND-IN / SPEC PARAM): bus 960 VDC, per-bay 50 A, bus 0.05 ohm/kft, bay pitch 12 ft, max drop 3 %, lateral ampacity 600 A, round trip (out+return)
Note: bus VDC stand-in sits in the 960 VDC max PUBLISHED ANALOG class; pad V/A/AWG/spacing are SPEC pending.
Max bays per lateral span: 12 (by voltage drop 30, by ampacity 12; limiting: ampacity)
At limit: span 144.0 ft, V drop 4.68 V (0.487 %), I^2R loss 1.950 kW, feed current 600.0 A, delivered 576.0 kW
Roll-up for 201 doors (EST), end-fed laterals: 17 laterals (EST, parametric)
Roll-up for 201 doors (EST), center-fed laterals: 9 laterals (EST, parametric)

 N bays   Vdrop V  Vdrop %  loss kW  feed A
      1      0.06    0.006    0.003    50.0
      2      0.18    0.019    0.015   100.0
      3      0.36    0.038    0.042   150.0
      4      0.60    0.063    0.090   200.0
      5      0.90    0.094    0.165   250.0
      6      1.26    0.131    0.273   300.0
      7      1.68    0.175    0.420   350.0
      8      2.16    0.225    0.612   400.0
      9      2.70    0.281    0.855   450.0
     10      3.30    0.344    1.155   500.0
     11      3.96    0.413    1.518   550.0
     12      4.68    0.487    1.950   600.0
     13      5.46    0.569    2.457   650.0  <- over limit
     14      6.30    0.656    3.045   700.0  <- over limit
     15      7.20    0.750    3.720   750.0  <- over limit
     16      8.16    0.850    4.488   800.0  <- over limit
     17      9.18    0.956    5.355   850.0  <- over limit
     18     10.26    1.069    6.327   900.0  <- over limit
     19     11.40    1.187    7.410   950.0  <- over limit
     20     12.60    1.313    8.610  1000.0  <- over limit
     21     13.86    1.444    9.933  1050.0  <- over limit
     22     15.18    1.581   11.385  1100.0  <- over limit
     23     16.56    1.725   12.972  1150.0  <- over limit
     24     18.00    1.875   14.700  1200.0  <- over limit
     25     19.50    2.031   16.575  1250.0  <- over limit
     26     21.06    2.194   18.603  1300.0  <- over limit
     27     22.68    2.363   20.790  1350.0  <- over limit
     28     24.36    2.538   23.142  1400.0  <- over limit
     29     26.10    2.719   25.665  1450.0  <- over limit
     30     27.90    2.906   28.365  1500.0  <- over limit
     31     29.76    3.100   31.248  1550.0  <- over limit
     32     31.68    3.300   34.320  1600.0  <- over limit

PARAMETRIC SWEEP -- NOT A LOCKED SPEC (all inputs TEST STAND-IN / SPEC PARAM)
varied                   value  N_vdrop  N_amp  N_max  limiting          span ft  Vdrop V  Vdrop %  loss kW  feed A
-------------------------------------------------------------------------------------------------------------------
per_bay_amps                25       43     24     24  ampacity            288.0     9.00    0.938    3.675   600.0
per_bay_amps                50       30     12     12  ampacity            144.0     4.68    0.487    1.950   600.0
per_bay_amps                66       26      9      9  ampacity            108.0     3.56    0.371    1.490   594.0
bus_ohm_per_kft          0.025       43     12     12  ampacity            144.0     2.34    0.244    0.975   600.0
bus_ohm_per_kft           0.05       30     12     12  ampacity            144.0     4.68    0.487    1.950   600.0
bus_ohm_per_kft            0.1       21     12     12  ampacity            144.0     9.36    0.975    3.900   600.0
bay_pitch_ft                10       33     12     12  ampacity            120.0     3.90    0.406    1.625   600.0
bay_pitch_ft                12       30     12     12  ampacity            144.0     4.68    0.487    1.950   600.0
bay_pitch_ft                14       28     12     12  ampacity            168.0     5.46    0.569    2.275   600.0
lateral_ampacity_a         300       30      6      6  ampacity             72.0     1.26    0.131    0.273   300.0
lateral_ampacity_a         600       30     12     12  ampacity            144.0     4.68    0.487    1.950   600.0
lateral_ampacity_a         900       30     18     18  ampacity            216.0    10.26    1.069    6.327   900.0
max_vdrop_pct                2       24     12     12  ampacity            144.0     4.68    0.487    1.950   600.0
max_vdrop_pct                3       30     12     12  ampacity            144.0     4.68    0.487    1.950   600.0
max_vdrop_pct                5       39     12     12  ampacity            144.0     4.68    0.487    1.950   600.0
```

## Verified sample output: summer 24 h
```
24-HOUR FORT WORTH (LOOP 820, 32.8 deg N) WAREHOUSE + EQUALIZE SIM -- SUMMER (2026-06-21)  [TEST STAND-IN / SPEC PARAM; clear-sky EST]
Sunrise 05:21 / sunset 19:40 US Central standard time, day length 14.31 h
Rooftop PV 150,000 sq ft -> 2,787.1 kW_dc (TEST STAND-IN area/eff); peak 1,934.0 kW; day energy 16,344.0 kWh
Wall packs: 201 x 100 W = 20.10 kW on 480 VAC 3-phase, PF 0.95 -> I_L 25.45 A; dusk-to-dawn energy 194.3 kWh (PV 13.4 / bank 180.9 / AC drop 0.0 kWh)
Building bank 22.0 MWh (EST), 105 Powerpack 2 4HR analogs (unit kWh TEST STAND-IN), power limit 5,775 kW (55 kW / 66 A / 960 VDC ANALOG per unit)
Bank SOC start 0.500, min 0.177, max 0.917, end 0.914; net bank change +9,102.2 kWh
Loaded bays 40 (TEST STAND-IN), trailer pack 548 kWh (CARB Semi-class PUBLISHED ANALOG), per-bay pad limit 25 kW (TEST STAND-IN; pad amps SPEC pending)
Fleet need to target SOC 0.80: 8,768.0 kWh; trailer SOC end avg 0.800; shortfall 0.0 kWh
Pad equalize: bank -> trailers 9,000.0 kWh (bank side); trailers -> bank backfeed 2,984.4 kWh (trailer side); PV direct -> trailers 0.0 kWh
Trailer-skin PV total 5,903.5 kWh, of which idle-bay trailers (pad IDLE) 2,530.1 kWh into their modules
FLAG: warehouse AC drop alone cannot charge the fleet -> covers 0.0 kWh. Rooftop PV + building bank + loaded-bay equalize covered 100.0 % of fleet need.
Losses 1,653.0 kWh; curtailed 0.0 kWh; unserved wall-pack 0.0 kWh
CONSERVATION: in 22,247.487 - out 1,847.276 - dStored 20,400.211 - losses 1,652.976 - curtailed 0.000 = residual 1.455e-11 kWh (out = wall packs + losses + curtailed); max hourly |err| 6.253e-12 kWh; OK(<1e-6) = True

  h  roof kW  wp kW  skin kW  bank>tr  tr>bank  SOC bank  SOC trl
  0      0.0  20.10     0.00   1000.0      0.0     0.454    0.442
  1      0.0  20.10     0.00   1000.0      0.0     0.407    0.485
  2      0.0  20.10     0.00   1000.0      0.0     0.361    0.527
  3      0.0  20.10     0.00   1000.0      0.0     0.314    0.570
  4      0.0  20.10     0.00   1000.0      0.0     0.268    0.612
  5     36.1   6.70     0.19   1000.0      0.0     0.224    0.655
  6    302.0   0.00     1.56   1000.0      0.0     0.191    0.700
  7    711.3   0.00     3.67   1000.0      0.0     0.177    0.750
  8   1126.6   0.00     5.81   1000.0      0.0     0.180    0.803
  9   1478.7   0.00     7.63      0.0     60.1     0.246    0.814
 10   1737.4   0.00     8.97      0.0    305.2     0.334    0.816
 11   1890.3   0.00     9.75      0.0    358.6     0.431    0.818
 12   1934.0   0.00     9.98      0.0    390.2     0.531    0.818
 13   1869.8   0.00     9.65      0.0    399.2     0.629    0.818
 14   1702.1   0.00     8.78      0.0    385.9     0.718    0.816
 15   1438.3   0.00     7.42      0.0    351.3     0.795    0.814
 16   1092.1   0.00     5.64      0.0    296.9     0.855    0.810
 17    690.9   0.00     3.57      0.0    225.4     0.894    0.807
 18    296.9   0.00     1.53      0.0    142.6     0.913    0.803
 19     37.5   6.70     0.19      0.0     61.3     0.917    0.800
 20      0.0  20.10     0.00      0.0      7.7     0.917    0.800
 21      0.0  20.10     0.00      0.0      0.0     0.916    0.800
 22      0.0  20.10     0.00      0.0      0.0     0.915    0.800
 23      0.0  20.10     0.00      0.0      0.0     0.914    0.800
```

## Verified sample output: winter 24 h
```
24-HOUR FORT WORTH (LOOP 820, 32.8 deg N) WAREHOUSE + EQUALIZE SIM -- WINTER (2026-12-21)  [TEST STAND-IN / SPEC PARAM; clear-sky EST]
Sunrise 07:28 / sunset 17:27 US Central standard time, day length 9.99 h
Rooftop PV 150,000 sq ft -> 2,787.1 kW_dc (TEST STAND-IN area/eff); peak 1,157.7 kW; day energy 6,865.5 kWh
Wall packs: 201 x 100 W = 20.10 kW on 480 VAC 3-phase, PF 0.95 -> I_L 25.45 A; dusk-to-dawn energy 281.4 kWh (PV 20.1 / bank 261.3 / AC drop 0.0 kWh)
Building bank 22.0 MWh (EST), 105 Powerpack 2 4HR analogs (unit kWh TEST STAND-IN), power limit 5,775 kW (55 kW / 66 A / 960 VDC ANALOG per unit)
Bank SOC start 0.500, min 0.102, max 0.454, end 0.415; net bank change -1,861.8 kWh
Loaded bays 40 (TEST STAND-IN), trailer pack 548 kWh (CARB Semi-class PUBLISHED ANALOG), per-bay pad limit 25 kW (TEST STAND-IN; pad amps SPEC pending)
Fleet need to target SOC 0.80: 8,768.0 kWh; trailer SOC end avg 0.800; shortfall 0.0 kWh
Pad equalize: bank -> trailers 9,352.9 kWh (bank side); trailers -> bank backfeed 1,356.6 kWh (trailer side); PV direct -> trailers 0.0 kWh
Trailer-skin PV total 2,479.8 kWh, of which idle-bay trailers (pad IDLE) 1,062.8 kWh into their modules
FLAG: warehouse AC drop alone cannot charge the fleet -> covers 0.0 kWh. Rooftop PV + building bank + loaded-bay equalize covered 100.0 % of fleet need.
Losses 1,095.0 kWh; curtailed 0.0 kWh; unserved wall-pack 0.0 kWh
CONSERVATION: in 9,345.341 - out 1,376.378 - dStored 7,968.963 - losses 1,094.978 - curtailed 0.000 = residual -1.819e-12 kWh (out = wall packs + losses + curtailed); max hourly |err| 2.792e-12 kWh; OK(<1e-6) = True

  h  roof kW  wp kW  skin kW  bank>tr  tr>bank  SOC bank  SOC trl
  0      0.0  20.10     0.00   1000.0      0.0     0.454    0.442
  1      0.0  20.10     0.00   1000.0      0.0     0.407    0.485
  2      0.0  20.10     0.00   1000.0      0.0     0.361    0.527
  3      0.0  20.10     0.00   1000.0      0.0     0.314    0.570
  4      0.0  20.10     0.00   1000.0      0.0     0.268    0.612
  5      0.0  20.10     0.00   1000.0      0.0     0.222    0.655
  6      0.0  20.10     0.00   1000.0      0.0     0.175    0.697
  7     25.4  10.05     0.13   1000.0      0.0     0.130    0.740
  8    267.5   0.00     1.38    874.6      0.0     0.102    0.780
  9    614.1   0.00     3.17    478.3      0.0     0.107    0.806
 10    913.1   0.00     4.71      0.0    126.8     0.152    0.809
 11   1100.9   0.00     5.68      0.0    188.5     0.207    0.810
 12   1157.7   0.00     5.97      0.0    227.2     0.267    0.811
 13   1080.7   0.00     5.58      0.0    238.9     0.324    0.810
 14    878.1   0.00     4.53      0.0    223.1     0.371    0.808
 15    574.2   0.00     2.96      0.0    181.2     0.403    0.805
 16    236.6   0.00     1.22      0.0    118.5     0.419    0.802
 17     17.2  10.05     0.09      0.0     48.8     0.421    0.800
 18      0.0  20.10     0.00      0.0      3.6     0.420    0.800
 19      0.0  20.10     0.00      0.0      0.0     0.419    0.800
 20      0.0  20.10     0.00      0.0      0.0     0.418    0.800
 21      0.0  20.10     0.00      0.0      0.0     0.417    0.800
 22      0.0  20.10     0.00      0.0      0.0     0.416    0.800
 23      0.0  20.10     0.00      0.0      0.0     0.415    0.800
```

## Key sample numbers
| Metric | Summer (Jun 21) | Winter (Dec 21) | Label |
|---|---|---|---|
| Sunrise / sunset (CST) | 05:21 / 19:40 | 07:28 / 17:27 | EST clear-sky geometry |
| Rooftop PV day energy | 16,344.0 kWh | 6,865.5 kWh | TEST STAND-IN roof, EST clear sky |
| Rooftop PV peak | 1,934.0 kW | 1,157.7 kW | TEST STAND-IN |
| Wall-pack energy (dusk-dawn) | 194.3 kWh | 281.4 kWh | TEST STAND-IN fixtures |
| Wall-pack line current | 25.45 A | 25.45 A | 480 VAC 3-phase ANALOG |
| Bank SOC start / min / end | 0.500 / 0.177 / 0.914 | 0.500 / 0.102 / 0.415 | 22.0 MWh EST bank |
| Bank -> trailers (bank side) | 9,000.0 kWh | 9,352.9 kWh | TEST STAND-IN |
| Trailers -> bank backfeed | 2,984.4 kWh | 1,356.6 kWh | TEST STAND-IN |
| Skin PV into idle-bay trailers | 2,530.1 kWh | 1,062.8 kWh | TEST STAND-IN |
| Fleet need covered by roof + bank + equalize | 100 % | 100 % | AC drop covers 0 kWh |
| Conservation residual | 1.5e-11 kWh | -1.8e-12 kWh | check < 1e-6 |

Stress case (winter, roof cut to 20,000 sq ft, 80 loaded bays, TEST STAND-IN): bank ends at its 0.10 floor, fleet need 17,536 kWh is 66.8 % covered (shortfall 5,824.9 kWh), AC drop supplies 152.9 kWh of wall-pack lighting only, residual -1.0e-11 kWh. This shows the flag working when roof + bank cannot fully cover the fleet.

## Bay-62 First-Believer
- Lamp states: CONDUCTING green, IDLE dim, WORN amber, FAULT red, on their own non-HV loop.
- CONDUCTING requires both feet closed, not on a seam, pan not flooded/iced, wear below threshold, no fault latch. Cocked trailer, seam and flooded/iced give IDLE with 0 W. Evaluation order FAULT > WORN > CONDUCTING > IDLE.
- Bay 62 FAULT or WORN leaves bays 61 and 63 CONDUCTING and 200 of 201 doors (EST) conducting.
- Skin PV still feeds trailer modules when the pad is IDLE.
- Tape checklist (8 unmeasured SPEC items): pad volts; pad amps / fault current; cassette length; gear-line offset from dock wall (53 and pup); frame-width tape; SKU price; service-life cycles; lateral spacing / conductor size.

## Plugging in real numbers once the pad unpauses
1. Run `python3 cli.py bay62-check` at the bench and fill the 8 checklist items from tape/bench measurements. Record them; do not back-fill guesses.
2. Lateral: `python3 cli.py lateral-sweep --bus-vdc <measured> --per-bay-amps <measured> --bus-ohm-per-kft <measured> --bay-pitch-ft <measured door pitch> --lateral-ampacity-a <measured> --max-vdrop-pct <limit>`. The CLI defaults are stand-ins.
3. Day sim: edit `SAMPLE` in `plant_sim/scenarios.py` (roof area, wall packs, loaded bays, per-bay pad kW, skin areas, unit kWh) or call `sample_day(season, **overrides)`.
4. Bay wear threshold: set `wear_threshold` per cassette from measured service-life cycles.
5. Re-run `.venv/bin/python -m pytest -q tests` after any change.

## Not touched
No existing file was modified or deleted. vc240 golden, Chris's Razr, Play Store, money and outside messages were not touched. tinkabot's Nov 10 tool-sweep file is missing from the box; that is noted in SOLVER-EVAL.md.
