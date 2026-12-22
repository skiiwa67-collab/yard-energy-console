# Solver evaluation: pandapower vs PyPSA vs pure-Python/NumPy
Strip Electrical, Dec 21, 2026 (CT). Closes the solver-choice item from tinkabot's Nov 10 tool sweep.

Note: `/workspace/agent-backups/Tinkabot/2026-11-10-tool-sweep.md` is **not present** on the box (checked Dec 21, 2026). The versions it reportedly recommended (pandapower 3.5.6, PyPSA 1.4.0) are exactly the versions that installed, so the comparison below uses those.

## Environment (measured)
| Item | Value |
|---|---|
| OS / CPU | Debian 13 (trixie), Intel Xeon, 8 vCPU |
| System Python | 3.13.5; numpy 2.5.5, scipy 1.18.1, pandas 3.0.6; no pip module (`uv` 0.13.8 used) |
| System had pandapower / pypsa / pytest? | No / No / No |
| Local venv | `/workspace/strip-electrical-plant-sim/.venv` (system packages untouched) |
| Venv packages | pandapower 3.5.6, pypsa 1.4.0, pytest 9.2.0, numpy 2.4.6, pandas 2.3.3 (pinned, see below) |
| Venv size | 1.1 GB |

## Install timings (measured, `uv pip install`, wheels cached by uv)
| Package | Wall time (first install) | Wall time (repeat, warm cache, scratch venv) | Result |
|---|---|---|---|
| pandapower 3.5.6 (+22 deps) | 2.32 s | 0.51 s | OK |
| pypsa 1.4.0 (+extras) | 5.06 s | 0.93 s | OK |
| pytest 9.2.0 | 0.12 s | n/a | OK |

Logs: `eval_logs/install_pandapower.log`, `eval_logs/install_pypsa.log`, `eval_logs/install_pytest.log`.

### Compatibility issue found (and fixed inside the venv)
- Installing PyPSA after pandapower upgraded pandas to **3.1.2**. With pandas 3.1.2, `pandapower.create_bus_dc()` fails: `TypeError: Invalid value 'True' for dtype 'float64'` (pandas 3 dtype change), so pandapower DC-bus models could not be built.
- Fix: `uv pip install --python .venv/bin/python 'pandas<3'` gave pandas **2.3.3**. Both pandapower (AC + DC) and PyPSA then run. Only the local venv changed.
- pandapower also warns `numba cannot be imported ... numba functions are disabled`; benchmarks ran with `numba=False`. numba would speed pandapower up but was not installed.

## Import timings (measured, median of 3 fresh processes)
| Module | Import time |
|---|---|
| numpy | 0.17 s |
| pandapower 3.5.6 | 2.65 s |
| pypsa 1.4.0 | 1.73 s |

## Benchmark: DFW Node warehouse plant (sizes are TEST STAND-IN / SPEC PARAM)
- **480 VAC 3-phase** (PUBLISHED ANALOG site interconnect, **not the pad**): utility AC drop -> 150 ft service feeder -> warehouse main bus; branches (100 ft each) to the wall-pack lighting panel (20.1 kW = 201 x 100 W, PF 0.95), the rooftop PV inverter (1,500 kW) and the bidirectional building powerpack PCS (800 kW). Two cases: PCS discharging to AC, PCS charging from AC.
- **DC pad-bus** at 960 VDC (Powerpack 2 4HR max, PUBLISHED ANALOG class): building bank -> 120 ft DC lateral -> 12 cassette-bus bay taps at 12 ft pitch, 25 kW per loaded bay, round-trip resistance. Two directions: powerpacks -> trailers, and trailer backfeed -> powerpacks.
- All lengths, ohm/kft, kW and pitch values above are TEST STAND-IN / SPEC PARAM; lateral spacing, conductor size, pad V and pad A remain SPEC pending.

## Solve timings and accuracy (measured; median of 20 runs, model build + solve each call)
| Case | Solver | Median solve (ms) | Result vs reference |
|---|---|---|---|
| AC, PCS discharging | NumPy backward/forward sweep (reference) | 0.075 | voltages 1.000000 / 1.063893 / 1.062951 / 1.121617 / 1.095493 pu; losses 237.43 kW |
| | pandapower `runpp` | 142.1 | max abs diff 0.0 pu; same losses |
| | PyPSA `pf` | 313.7 | max abs diff 0.0 pu; same losses |
| AC, PCS charging | NumPy BFS | 0.068 | 1.000000 / 1.016542 / 1.015556 / 1.076647 / 0.981023 pu; losses 123.35 kW |
| | pandapower `runpp` | 141.2 | max abs diff 0.0 pu |
| | PyPSA `pf` | 316.0 | max abs diff 0.0 pu |
| DC, to trailers | NumPy nonlinear (constant power, Newton, 3 it) | 0.51 | far-end 0.995884 pu; I2R loss 1.0047 kW |
| | NumPy linear (closed form) | 0.004 | far-end 0.995898 pu; loss 0.9977 kW |
| | pandapower `rundcpp` | 165.6 | matches NumPy linear to 0.0 pu; differs from nonlinear by 1.5e-5 pu; **reports DC loss 0.0 kW** |
| | PyPSA `lpf` (DC sub-network) | 367.5 | matches NumPy linear to 0.0 pu; differs from nonlinear by 1.5e-5 pu; **reports loss 0.0 kW** |
| DC, backfeed | NumPy nonlinear | 0.50 | far-end 1.004087 pu; loss 0.9909 kW |
| | NumPy linear | 0.004 | far-end 1.004102 pu; loss 0.9977 kW |
| | pandapower `rundcpp` | 349.6 (min 198.0) | matches linear; loss reported 0.0 kW |
| | PyPSA `lpf` | 392.0 | matches linear; loss reported 0.0 kW |

Raw data: `eval_logs/solver_eval_results.json`, `eval_logs/solver_eval_stdout.txt`.

Reading the AC voltages: the TEST STAND-IN feeder impedances plus 1,500 kW PV export push some buses above 1.06 pu. That is a property of the stand-in benchmark, not a site finding; it only serves to compare solvers, and all three agree exactly.

## Findings on the DC pad bus
- pandapower: `rundcpp` needs a dummy AC bus with an `ext_grid`; otherwise it raises `ValueError: max() iterable argument is empty` / `UserWarning: No reference bus is available`. `runpp` leaves DC line flows at 0. DC voltages are not written to `res_bus_dc.vm_pu` (stays 1.0); they sit in `net._ppc["internal"]["V"]` as pu deviations. DC line losses are reported as 0.
- PyPSA: `pf()` on a DC sub-network raises `AttributeError: 'SubNetwork' object has no attribute 'Y'`. `lpf()` works and writes DC voltages to `buses_t.v_mag_pu`, but it is linear and lossless (p0 = -p1).
- Both packages therefore give the **linearized** DC answer. The shipped lateral solver (`plant_sim/dc_lateral.py`) uses the exact closed form / nodal sum, and the NumPy nonlinear solver adds the constant-power correction (about 1.5e-5 pu here, larger at bigger drops).

## Strengths and weaknesses
| | pandapower 3.5.6 | PyPSA 1.4.0 | Pure Python / NumPy (shipped) |
|---|---|---|---|
| 480 VAC plant load flow | Strong: full AC PF, std types, transformer models, short-circuit, unbalanced 3-ph | Strong: nonlinear AC PF agrees exactly; built for time series | Adequate for the small radial feeder; no meshed/transformer library |
| DC pad-bus equalization | Possible but awkward (dummy AC slack, voltages hidden in internals, losses 0) | `lpf` works on DC carrier; `pf` fails; losses 0 | Exact closed form + nonlinear constant-power; reports I2R loss; both directions |
| 24 h bidirectional equalize / SOC | Needs external loop | Strong: storage units, multi-snapshot optimize | Simple documented dispatch with exact conservation check |
| Speed on this small case | ~140-350 ms per solve | ~310-390 ms per solve | < 1 ms |
| Footprint | 1.1 GB venv together with PyPSA | same venv | stdlib + numpy only |
| Dependency risk | pandas 3 break on DC buses | pulled pandas 3 | none |

## Recommendation for Strip Electrical
1. **Keep the pure-Python/NumPy core as the shipped engine** for the DC cassette-bus / lateral envelope, Bay-62 logic and the 24 h equalize balance. It is exact for the ladder, reports I2R losses, needs no extra packages, and is covered by the tests.
2. **Use pandapower 3.5.6 as the cross-check / scale-up tool for the 480 VAC 3-phase warehouse plant** (wall packs, rooftop PV inverter, powerpack PCS, later transformers and short-circuit), pinned with `pandas<3` in the local venv.
3. **Use PyPSA 1.4.0 if/when the question becomes multi-day dispatch optimization** (scheduling bank charge/discharge and loaded-bay equalize over many days); its storage and snapshot optimization fits that better.
4. Do not rely on either package for DC pad-bus voltage drop or I2R loss without post-processing; both are linearized and report zero DC losses.
