#!/usr/bin/env python3
"""pandapower vs PyPSA vs pure-Python/NumPy evaluation on a DFW Node warehouse plant benchmark.

Benchmark (all sizes TEST STAND-IN / SPEC PARAM unless labeled ANALOG/EST):
  480 VAC 3-phase (PUBLISHED ANALOG site interconnect, NOT the pad):
    utility/AC drop -- service feeder -- warehouse main bus
      main bus -- wall-pack lighting panel (LED wall packs)
      main bus -- rooftop PV inverter
      main bus -- bidirectional building powerpack PCS (inverter)
  DC pad-bus (960 VDC max PUBLISHED ANALOG class) as radial ladder:
    building bank DC bus -> DC lateral -> cassette-bus segments -> bay taps (loaded bays)
    solved for both flow directions (powerpacks -> trailers, and backfeed).

Run with the local venv:  .venv/bin/python eval_solvers.py
Writes eval_logs/solver_eval_results.json.
"""
from __future__ import annotations

import json
import math
import platform
import statistics
import subprocess
import sys
import time
from pathlib import Path

import numpy as np

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from plant_sim.pv_and_wallpacks import three_phase_line_current_a  # noqa: E402

KM_PER_KFT = 0.3048

# ---------------- benchmark inputs (TEST STAND-IN / SPEC PARAM) ----------------
BM = {
    "ac_v_ll": 0.480,                  # kV, 480 VAC 3-phase PUBLISHED ANALOG
    "service_len_ft": 150.0,
    "service_r_ohm_per_kft": 0.050,   # TEST STAND-IN
    "service_x_ohm_per_kft": 0.040,   # TEST STAND-IN
    "branch_len_ft": 100.0,
    "branch_r_ohm_per_kft": 0.100,    # TEST STAND-IN
    "branch_x_ohm_per_kft": 0.045,    # TEST STAND-IN
    "wallpack_kw": 20.1,              # 201 x 100 W TEST STAND-IN
    "wallpack_pf": 0.95,
    "roof_pv_kw": 1500.0,             # TEST STAND-IN daytime inverter output
    "roof_pv_pf": 1.0,
    "pcs_kw": 800.0,                  # TEST STAND-IN powerpack PCS exchange
    "pcs_pf": 1.0,
    "dc_v": 0.960,                    # kV, 960 VDC max PUBLISHED ANALOG class
    "lateral_len_ft": 120.0,          # TEST STAND-IN (lateral spacing SPEC pending)
    "lateral_r_ohm_per_kft": 0.025,   # TEST STAND-IN (conductor size SPEC pending)
    "bay_pitch_ft": 12.0,             # TEST STAND-IN (pitch SPEC pending)
    "n_bays": 12,                     # TEST STAND-IN
    "bay_kw": 25.0,                   # TEST STAND-IN per loaded bay
    "cassette_r_ohm_per_kft": 0.050,  # TEST STAND-IN
}


def ft_to_km(ft: float) -> float:
    return ft * KM_PER_KFT / 1000.0


def per_kft_to_per_km(x: float) -> float:
    return x / KM_PER_KFT


def q_from_p_pf(p_kw: float, pf: float) -> float:
    return p_kw * math.tan(math.acos(pf))


def timeit(fn, repeats: int = 20):
    fn()  # warm-up
    ts = []
    out = None
    for _ in range(repeats):
        t0 = time.perf_counter()
        out = fn()
        ts.append(time.perf_counter() - t0)
    return out, {"median_ms": 1000 * statistics.median(ts), "min_ms": 1000 * min(ts), "repeats": repeats}


def import_time(module: str) -> float:
    code = f"import time; t=time.perf_counter(); import {module}; print(time.perf_counter()-t)"
    vals = []
    for _ in range(3):
        r = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True)
        vals.append(float(r.stdout.strip().splitlines()[-1]))
    return statistics.median(vals)


# ---------------- pure NumPy / Python reference solvers ----------------
def np_ac_radial(b: dict, pcs_mode: str) -> dict:
    """Backward/forward sweep on the 4-bus radial 480 V feeder, per-unit, 3-phase balanced.
    pcs_mode: 'charge' (PCS draws from AC) or 'discharge' (PCS injects to AC)."""
    s_base_kva = 1000.0
    v_base = b["ac_v_ll"]  # kV
    z_base = v_base ** 2 / (s_base_kva / 1000.0)
    def z_pu(length_ft, r, x):
        return complex(r * length_ft / 1000.0, x * length_ft / 1000.0) / z_base
    z_svc = z_pu(b["service_len_ft"], b["service_r_ohm_per_kft"], b["service_x_ohm_per_kft"])
    z_br = z_pu(b["branch_len_ft"], b["branch_r_ohm_per_kft"], b["branch_x_ohm_per_kft"])
    wp = complex(b["wallpack_kw"], q_from_p_pf(b["wallpack_kw"], b["wallpack_pf"])) / s_base_kva
    pv = complex(-b["roof_pv_kw"], -q_from_p_pf(b["roof_pv_kw"], b["roof_pv_pf"]) if b["roof_pv_pf"] < 1 else 0.0) / s_base_kva
    sgn = 1.0 if pcs_mode == "charge" else -1.0
    pcs = complex(sgn * b["pcs_kw"], 0.0) / s_base_kva
    # buses: 0 slack, 1 main, 2 wallpack panel, 3 pv inverter, 4 pcs
    parent = {1: 0, 2: 1, 3: 1, 4: 1}
    z = {1: z_svc, 2: z_br, 3: z_br, 4: z_br}
    s_load = {0: 0j, 1: 0j, 2: wp, 3: pv, 4: pcs}
    V = {i: 1 + 0j for i in range(5)}
    for _ in range(200):
        I_load = {i: np.conj(s_load[i] / V[i]) if s_load[i] != 0 else 0j for i in range(5)}
        I_br = {}
        for i in (4, 3, 2, 1):
            I_br[i] = I_load[i] + sum(I_br[c] for c in parent if parent[c] == i)
        Vn = {0: 1 + 0j}
        for i in (1, 2, 3, 4):
            Vn[i] = Vn[parent[i]] - z[i] * I_br[i]
        if max(abs(Vn[i] - V[i]) for i in range(5)) < 1e-13:
            V = Vn
            break
        V = Vn
    s_slack = V[0] * np.conj(I_br[1]) * s_base_kva
    losses = sum(z[i].real * abs(I_br[i]) ** 2 for i in I_br) * s_base_kva
    return {"vm_pu": [abs(V[i]) for i in range(5)], "slack_kw": s_slack.real, "losses_kw": losses}


def np_dc_ladder(b: dict, direction: str, nonlinear: bool = True) -> dict:
    """Radial DC ladder: bank bus (slack V) - lateral - cassette segments - bay taps.
    Round trip resistance (out + return). Constant-power bay loads/injections solved by
    Newton on nodal voltages (nonlinear) or as constant-current at nominal V (linear)."""
    n = b["n_bays"]
    V0 = b["dc_v"] * 1000.0
    r_lat = 2.0 * b["lateral_r_ohm_per_kft"] * b["lateral_len_ft"] / 1000.0
    r_seg = 2.0 * b["cassette_r_ohm_per_kft"] * b["bay_pitch_ft"] / 1000.0
    # nodes: 0 slack, 1 lateral end (= first cassette node), 2..n further taps; bays at nodes 1..n
    R = [r_lat] + [r_seg] * (n - 1)   # segment j connects node j -> j+1
    sgn = 1.0 if direction == "to_trailers" else -1.0
    P = sgn * b["bay_kw"] * 1000.0
    N = n + 1
    if not nonlinear:
        I = P / V0
        vdrop = [0.0] * N
        for j in range(n):
            # current in segment j (node j -> j+1) = sum of bay currents at nodes j+1..n
            i_seg = (n - j) * I
            vdrop[j + 1] = vdrop[j] + i_seg * R[j]
        V = [V0 - vdrop[j] for j in range(N)]
        loss = 0.0
        for j in range(n):
            loss += ((n - j) * I) ** 2 * R[j]
        return {"v_pu": [v / V0 for v in V], "loss_kw": loss / 1000.0, "iters": 1}
    V = np.full(N, V0)
    iters = 0
    converged = False
    for it in range(100):
        iters = it + 1
        # nodal currents drawn: node j>=1 draws P/V_j
        def mismatch(Vx):
            Iinj = np.zeros(N)
            for j in range(1, N):
                Iinj[j] = -P / Vx[j]
            # branch currents from downstream sums
            f = np.zeros(N)
            for j in range(1, N):
                # KCL at node j: (V_{j-1}-V_j)/R_{j-1} - (V_j - V_{j+1})/R_j + Iinj_j = 0
                cur = (Vx[j - 1] - Vx[j]) / R[j - 1]
                if j < N - 1:
                    cur -= (Vx[j] - Vx[j + 1]) / R[j]
                f[j] = cur + Iinj[j]
            return f[1:]
        F = mismatch(V)
        if np.max(np.abs(F)) < 1e-9:
            converged = True
            break
        J = np.zeros((N - 1, N - 1))
        eps = 1e-4
        for c in range(1, N):
            Vp = V.copy(); Vp[c] += eps
            Vm = V.copy(); Vm[c] -= eps
            J[:, c - 1] = (mismatch(Vp) - mismatch(Vm)) / (2 * eps)
        dV = np.linalg.solve(J, -F)
        V[1:] += dV
    loss = 0.0
    for j in range(n):
        loss += (V[j] - V[j + 1]) ** 2 / R[j]
    return {"v_pu": [v / V0 for v in V], "loss_kw": loss / 1000.0, "iters": iters, "converged": converged}


# ---------------- pandapower ----------------
def pp_ac(pp, b: dict, pcs_mode: str) -> dict:
    net = pp.create_empty_network(sn_mva=1.0)
    bus = [pp.create_bus(net, vn_kv=b["ac_v_ll"]) for _ in range(5)]
    pp.create_ext_grid(net, bus[0])
    pp.create_line_from_parameters(net, bus[0], bus[1], ft_to_km(b["service_len_ft"]),
                                   per_kft_to_per_km(b["service_r_ohm_per_kft"]),
                                   per_kft_to_per_km(b["service_x_ohm_per_kft"]), 0.0, max_i_ka=2.0)
    for k in (2, 3, 4):
        pp.create_line_from_parameters(net, bus[1], bus[k], ft_to_km(b["branch_len_ft"]),
                                       per_kft_to_per_km(b["branch_r_ohm_per_kft"]),
                                       per_kft_to_per_km(b["branch_x_ohm_per_kft"]), 0.0, max_i_ka=2.0)
    pp.create_load(net, bus[2], p_mw=b["wallpack_kw"] / 1000.0,
                   q_mvar=q_from_p_pf(b["wallpack_kw"], b["wallpack_pf"]) / 1000.0)
    pp.create_sgen(net, bus[3], p_mw=b["roof_pv_kw"] / 1000.0, q_mvar=0.0)
    pp.create_storage(net, bus[4], p_mw=(b["pcs_kw"] if pcs_mode == "charge" else -b["pcs_kw"]) / 1000.0,
                      max_e_mwh=22.0)
    pp.runpp(net, numba=False)
    return {"vm_pu": [float(x) for x in net.res_bus.vm_pu.values],
            "slack_kw": float(-net.res_ext_grid.p_mw.iloc[0] * 1000.0),
            "losses_kw": float(net.res_line.pl_mw.sum() * 1000.0)}


def pp_dc(pp, b: dict, direction: str) -> dict:
    n = b["n_bays"]
    net = pp.create_empty_network(sn_mva=1.0)
    ab = pp.create_bus(net, vn_kv=b["ac_v_ll"])
    pp.create_ext_grid(net, ab)  # rundcpp refuses a net with no AC reference bus
    d = [pp.create_bus_dc(net, vn_kv=b["dc_v"]) for _ in range(n + 1)]
    pp.create_source_dc(net, d[0], vm_pu=1.0)
    pp.create_line_dc_from_parameters(net, d[0], d[1], ft_to_km(b["lateral_len_ft"]),
                                      per_kft_to_per_km(2.0 * b["lateral_r_ohm_per_kft"]), max_i_ka=1.0)
    for k in range(1, n):
        pp.create_line_dc_from_parameters(net, d[k], d[k + 1], ft_to_km(b["bay_pitch_ft"]),
                                          per_kft_to_per_km(2.0 * b["cassette_r_ohm_per_kft"]), max_i_ka=1.0)
    sgn = 1.0 if direction == "to_trailers" else -1.0
    for k in range(1, n + 1):
        pp.create_load_dc(net, d[k], p_dc_mw=sgn * b["bay_kw"] / 1000.0)
    pp.rundcpp(net)
    internal = np.asarray(net._ppc["internal"]["V"], dtype=float)
    dev = internal[-len(d):]  # DC node 'angle' slot holds the DC voltage deviation (pu)
    return {"v_pu": [1.0 + float(x) for x in dev],
            "res_bus_dc_vm_pu": [float(x) for x in net.res_bus_dc.vm_pu.values],
            "reported_loss_kw": float(net.res_line_dc.pl_mw.sum() * 1000.0)}


# ---------------- PyPSA ----------------
def pypsa_ac(pypsa, b: dict, pcs_mode: str) -> dict:
    n = pypsa.Network()
    for i in range(5):
        n.add("Bus", f"b{i}", v_nom=b["ac_v_ll"])
    n.add("Generator", "grid", bus="b0", control="Slack")
    n.add("Line", "svc", bus0="b0", bus1="b1", r=b["service_r_ohm_per_kft"] * b["service_len_ft"] / 1000.0,
          x=b["service_x_ohm_per_kft"] * b["service_len_ft"] / 1000.0, s_nom=2.0)
    for k in (2, 3, 4):
        n.add("Line", f"br{k}", bus0="b1", bus1=f"b{k}", r=b["branch_r_ohm_per_kft"] * b["branch_len_ft"] / 1000.0,
              x=b["branch_x_ohm_per_kft"] * b["branch_len_ft"] / 1000.0, s_nom=2.0)
    n.add("Load", "wp", bus="b2", p_set=b["wallpack_kw"] / 1000.0,
          q_set=q_from_p_pf(b["wallpack_kw"], b["wallpack_pf"]) / 1000.0)
    n.add("Generator", "pv", bus="b3", control="PQ", p_set=b["roof_pv_kw"] / 1000.0)
    n.add("StorageUnit", "pcs", bus="b4", p_nom=b["pcs_kw"] / 1000.0, max_hours=4,
          p_set=(-b["pcs_kw"] if pcs_mode == "charge" else b["pcs_kw"]) / 1000.0)
    n.pf()
    vm = [float(n.buses_t.v_mag_pu[f"b{i}"].iloc[0]) for i in range(5)]
    p0 = n.lines_t.p0.iloc[0]
    p1 = n.lines_t.p1.iloc[0]
    losses = float((p0 + p1).sum() * 1000.0)
    slack = float(-n.buses_t.p["b0"].iloc[0] * 1000.0)
    return {"vm_pu": vm, "slack_kw": slack, "losses_kw": losses}


def pypsa_dc(pypsa, b: dict, direction: str) -> dict:
    n_b = b["n_bays"]
    n = pypsa.Network()
    for i in range(n_b + 1):
        n.add("Bus", f"d{i}", v_nom=b["dc_v"], carrier="DC")
    n.add("Generator", "bank", bus="d0", control="Slack")
    r_lat = 2.0 * b["lateral_r_ohm_per_kft"] * b["lateral_len_ft"] / 1000.0
    r_seg = 2.0 * b["cassette_r_ohm_per_kft"] * b["bay_pitch_ft"] / 1000.0
    n.add("Line", "lat", bus0="d0", bus1="d1", r=r_lat, x=r_lat, s_nom=1.0)
    for k in range(1, n_b):
        n.add("Line", f"s{k}", bus0=f"d{k}", bus1=f"d{k+1}", r=r_seg, x=r_seg, s_nom=1.0)
    sgn = 1.0 if direction == "to_trailers" else -1.0
    for k in range(1, n_b + 1):
        n.add("Load", f"bay{k}", bus=f"d{k}", p_set=sgn * b["bay_kw"] / 1000.0)
    n.lpf()
    vm = [float(n.buses_t.v_mag_pu[f"d{i}"].iloc[0]) for i in range(n_b + 1)]
    p0 = n.lines_t.p0.iloc[0]
    p1 = n.lines_t.p1.iloc[0]
    return {"v_pu": vm, "reported_loss_kw": float((p0 + p1).sum() * 1000.0)}


def maxdiff(a, b):
    return float(max(abs(x - y) for x, y in zip(a, b)))


def main() -> dict:
    res: dict = {"python": sys.version.split()[0], "platform": platform.platform(), "benchmark": BM,
                 "labels": "benchmark sizes are TEST STAND-IN / SPEC PARAM; 480 VAC and 960 VDC are PUBLISHED ANALOG class"}
    try:
        import pandapower as pp
        res["pandapower_version"] = pp.__version__
    except Exception as e:  # pragma: no cover
        pp = None
        res["pandapower_error"] = repr(e)
    try:
        import pypsa
        res["pypsa_version"] = pypsa.__version__
    except Exception as e:  # pragma: no cover
        pypsa = None
        res["pypsa_error"] = repr(e)
    import pandas
    res["numpy_version"] = np.__version__
    res["pandas_version"] = pandas.__version__
    res["import_time_s"] = {"numpy": import_time("numpy")}
    if pp is not None:
        res["import_time_s"]["pandapower"] = import_time("pandapower")
    if pypsa is not None:
        res["import_time_s"]["pypsa"] = import_time("pypsa")

    cases = {}
    for mode in ("discharge", "charge"):
        c = {}
        ref, t = timeit(lambda: np_ac_radial(BM, mode))
        c["numpy_bfs"] = {"result": ref, "timing": t}
        if pp is not None:
            r, t = timeit(lambda: pp_ac(pp, BM, mode))
            r["max_vm_diff_vs_numpy_pu"] = maxdiff(r["vm_pu"], ref["vm_pu"])
            c["pandapower"] = {"result": r, "timing": t}
        if pypsa is not None:
            r, t = timeit(lambda: pypsa_ac(pypsa, BM, mode))
            r["max_vm_diff_vs_numpy_pu"] = maxdiff(r["vm_pu"], ref["vm_pu"])
            c["pypsa"] = {"result": r, "timing": t}
        cases[f"ac_{mode}"] = c
    for direction in ("to_trailers", "backfeed"):
        c = {}
        nl, t = timeit(lambda: np_dc_ladder(BM, direction, nonlinear=True))
        lin, t2 = timeit(lambda: np_dc_ladder(BM, direction, nonlinear=False))
        c["numpy_nonlinear"] = {"result": nl, "timing": t}
        c["numpy_linear"] = {"result": lin, "timing": t2}
        if pp is not None:
            r, t = timeit(lambda: pp_dc(pp, BM, direction))
            r["max_v_diff_vs_numpy_linear_pu"] = maxdiff(r["v_pu"], lin["v_pu"])
            r["max_v_diff_vs_numpy_nonlinear_pu"] = maxdiff(r["v_pu"], nl["v_pu"])
            c["pandapower_rundcpp"] = {"result": r, "timing": t}
        if pypsa is not None:
            r, t = timeit(lambda: pypsa_dc(pypsa, BM, direction))
            r["max_v_diff_vs_numpy_linear_pu"] = maxdiff(r["v_pu"], lin["v_pu"])
            r["max_v_diff_vs_numpy_nonlinear_pu"] = maxdiff(r["v_pu"], nl["v_pu"])
            c["pypsa_lpf_dc"] = {"result": r, "timing": t}
        cases[f"dc_{direction}"] = c
    res["cases"] = cases
    res["wallpack_line_current_a_check"] = three_phase_line_current_a(BM["wallpack_kw"], 480.0, BM["wallpack_pf"])
    out = HERE / "eval_logs" / "solver_eval_results.json"
    out.write_text(json.dumps(res, indent=2, default=float))
    return res


if __name__ == "__main__":
    r = main()
    print(json.dumps({k: v for k, v in r.items() if k != "cases"}, indent=1, default=float))
    for name, c in r["cases"].items():
        print("==", name)
        for solver, d in c.items():
            rr = d["result"]
            v = rr.get("vm_pu", rr.get("v_pu"))
            extra = {k: (round(x, 6) if isinstance(x, float) else x) for k, x in rr.items()
                     if k not in ("vm_pu", "v_pu")}
            print(f"  {solver:<20} v={[round(x, 6) for x in v]}  {extra}  median {d['timing']['median_ms']:.2f} ms")
