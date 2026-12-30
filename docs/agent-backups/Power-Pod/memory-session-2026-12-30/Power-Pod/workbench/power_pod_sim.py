#!/usr/bin/env python3
"""
Power Pod Split-Mu Traction & Yaw simulator (Python 3 stdlib only).

US customary units throughout (ft, s, lb, slug = lb*s^2/ft, lb-ft, mph, deg).

ARCHITECTURE (POWER-POD.txt, Christopher Olsen, locked 2026-08-20)
  * Diesel keeps rear drive axle 1.
  * Two snap-on compact wheel-end drive units (Tesla Semi/Plaid torque-axle
    DENSITY ANALOG ONLY - no Tesla PO or badge claimed) bolt onto rear drive
    axle 2, one per wheel. Those units are the Power Pods.
  * Baseline "Diesel + Air ABS": both drive axles and the trailer braked by
    air, per-wheel ABS sampling at 20 Hz, first-order air-valve lag 60 ms,
    no independent per-wheel torque vectoring and no yaw feedback.
  * "Diesel + Power Pods": axle 1 and trailer keep the same air ABS; axle 2
    is braked by the two pods (motor brake / regen) with independent
    per-wheel slip control, 4 ms (250 Hz) traction loop, 2 ms first-order
    inverter torque response. Optional yaw-moment limiter (--yaw-limit).

NO HARDWARE SPECS ARE CLAIMED. The axle-2 motor brake torque cap is an
optional user scenario input (default None = no cap; limited only by tire grip).

MODEL
  Planar 3-DOF rigid tractor+trailer combination (u, v, r), 8 wheel ends
  (steer L/R, axle1 L/R, axle2 L/R, trailer tandem L/R). Wheel spin states
  for the 6 tractor wheel ends; trailer tandem slip by the same spin law.
  Tires: longitudinal Pacejka Magic Formula mu(slip); lateral force from
  slip angle with saturation at 0.95*mu_peak; combined slip by friction
  ellipse, with locked wheels losing lateral grip.
  Normal loads: static axle-group loads (labeled scenario assumptions;
  "loaded" is near the 12k steer / 34k tandem / 34k trailer legal split at 80k GCW), plus
  quasi-static longitudinal load transfer from deceleration.
  Integration: fixed 1 ms step, semi-implicit Euler on body states.
  Left side = +y. Left-side surface applies to all left wheels.
"""
from __future__ import annotations

import argparse
import json
import math
import sys

G = 32.174
MPH_TO_FTS = 1.4666667
DT = 0.001
STOP_FTS = 1.0 * MPH_TO_FTS   # 'stopped' = at or below 1 mph

# ------------------------------------------------------------------ tires
PACEJKA_C = 1.65
PACEJKA_E = 0.60
SURFACES = {
    "dry":  {"label": "Dry asphalt",     "mu_peak": 0.85, "slip_peak": 0.15},
    "wet":  {"label": "Wet DFW asphalt", "mu_peak": 0.55, "slip_peak": 0.12},
    "snow": {"label": "Packed snow",     "mu_peak": 0.28, "slip_peak": 0.10},
    "ice":  {"label": "Black ice",       "mu_peak": 0.12, "slip_peak": 0.06},
}
ALIASES = {"dry_asphalt": "dry", "wet_dfw": "wet", "packed_snow": "snow", "black_ice": "ice"}


def _magic(x, B, C, E, D):
    bx = B * x
    return D * math.sin(C * math.atan(bx - E * (bx - math.atan(bx))))


def _b_for_peak(slip_peak, C, E):
    # Peak of D*sin(C*atan(g)), g = bx - E*(bx - atan(bx)), occurs where
    # C*atan(g) = pi/2 (reachable since C > 1). g increases monotonically for
    # E < 1, so solve g(bx) = tan(pi/(2C)) by bisection; B = bx / slip_peak.
    target = math.tan(math.pi / (2.0 * C))
    lo, hi = 0.0, 1.0
    while hi - E * (hi - math.atan(hi)) < target:
        hi *= 2.0
    for _ in range(200):
        mid = 0.5 * (lo + hi)
        if mid - E * (mid - math.atan(mid)) < target:
            lo = mid
        else:
            hi = mid
    return 0.5 * (lo + hi) / slip_peak


def surface(name):
    key = ALIASES.get(name, name)
    if key not in SURFACES:
        raise ValueError("unknown surface %r; choose dry, wet, snow, ice" % (name,))
    s = dict(SURFACES[key])
    s["key"] = key
    s["B"] = _b_for_peak(s["slip_peak"], PACEJKA_C, PACEJKA_E)
    s["c_alpha"] = 5.5 + 4.0 * s["mu_peak"]   # lateral stiffness per unit load, 1/rad
    return s


def mu_long(slip, surf):
    """Signed longitudinal friction coefficient at signed slip ratio."""
    return _magic(slip, surf["B"], PACEJKA_C, PACEJKA_E, surf["mu_peak"])


def mu_slide(surf):
    return mu_long(1.0, surf)


# ------------------------------------------------------------------ vehicle
GEOM = {
    "wheel_radius_ft": 1.64,            # 22.5 in wheel, ~39 in tire dia
    "dual_inertia": 20.0,               # slug ft^2, dual wheel end (assumption)
    "steer_inertia": 12.0,              # slug ft^2, single steer wheel end
    "tandem_spacing_ft": 4.33,
    "half_track_drive_ft": 3.04,
    "half_track_steer_ft": 3.33,
    "tractor_wb_ft": 19.0,
    "fifth_wheel_ahead_tandem_ft": 1.0,
    "trailer_wb_ft": 38.0,
    "trailer_spread_ft": 4.0,
    "trailer_cg_frac": 0.55,
    "tractor_cg_behind_steer_ft": 9.0,
}
TRACTOR_LB = 18000.0
KINGPIN_SHARE = 0.50
LOADS = {
    "empty":  {"label": "Empty trailer", "trailer_lb": 13500.0, "h_cg_ft": 4.0},
    "light":  {"label": "Light trailer", "trailer_lb": 20000.0, "h_cg_ft": 4.5},
    "loaded": {"label": "Loaded trailer", "trailer_lb": 62000.0, "h_cg_ft": 6.0},
}
WHEEL_NAMES = ["steer_L", "steer_R", "axle1_L", "axle1_R", "axle2_L", "axle2_R",
               "trailer_L", "trailer_R"]


def static_loads(load):
    if load not in LOADS:
        raise ValueError("unknown load %r; choose empty, light, loaded" % (load,))
    tr = LOADS[load]["trailer_lb"]
    kp = KINGPIN_SHARE * tr
    steer = 0.50 * TRACTOR_LB + kp * GEOM["fifth_wheel_ahead_tandem_ft"] / GEOM["tractor_wb_ft"]
    tandem = TRACTOR_LB + kp - steer
    return {
        "load": load, "label": LOADS[load]["label"],
        "combo_lb": TRACTOR_LB + tr,
        "steer_axle_lb": steer,
        "diesel_axle1_lb": tandem / 2.0,
        "pod_axle2_lb": tandem / 2.0,
        "trailer_tandems_lb": tr - kp,
        "axle2_left_lb": tandem / 4.0,
        "axle2_right_lb": tandem / 4.0,
        "note": "Static scenario assumptions (loaded: ~10.6k steer / ~38.4k tandem / 31k trailer at 80k GCW)",
    }


def build_vehicle(load):
    st = static_loads(load)
    g = GEOM
    a1 = -g["tractor_wb_ft"] + g["tandem_spacing_ft"] / 2.0
    a2 = -g["tractor_wb_ft"] - g["tandem_spacing_ft"] / 2.0
    kp = -g["tractor_wb_ft"] + g["fifth_wheel_ahead_tandem_ft"]
    tt = kp - g["trailer_wb_ft"]
    hd, hs = g["half_track_drive_ft"], g["half_track_steer_ft"]
    raw = [
        (0.0, hs, st["steer_axle_lb"] / 2, g["steer_inertia"]),
        (0.0, -hs, st["steer_axle_lb"] / 2, g["steer_inertia"]),
        (a1, hd, st["diesel_axle1_lb"] / 2, g["dual_inertia"]),
        (a1, -hd, st["diesel_axle1_lb"] / 2, g["dual_inertia"]),
        (a2, hd, st["pod_axle2_lb"] / 2, g["dual_inertia"]),
        (a2, -hd, st["pod_axle2_lb"] / 2, g["dual_inertia"]),
        (tt, hd, st["trailer_tandems_lb"] / 2, g["dual_inertia"] * 2.0),
        (tt, -hd, st["trailer_tandems_lb"] / 2, g["dual_inertia"] * 2.0),
    ]
    x_tr = -g["tractor_cg_behind_steer_ft"]
    x_tl = kp - g["trailer_cg_frac"] * g["trailer_wb_ft"]
    x_cg = (TRACTOR_LB * x_tr + LOADS[load]["trailer_lb"] * x_tl) / st["combo_lb"]
    m_tr, m_tl = TRACTOR_LB / G, LOADS[load]["trailer_lb"] / G
    iz = m_tr * (7.0 ** 2 + (x_tr - x_cg) ** 2) + m_tl * (14.0 ** 2 + (x_tl - x_cg) ** 2)
    wheels = [{"name": WHEEL_NAMES[i], "x": x - x_cg, "y": y, "fz0": fz, "iw": iw}
              for i, (x, y, fz, iw) in enumerate(raw)]
    return {"m": st["combo_lb"] / G, "iz": iz, "h": LOADS[load]["h_cg_ft"],
            "wheels": wheels, "static": st}


# ------------------------------------------------------------------ controllers
ABS_PERIOD = 1.0 / 20.0
ABS_LAG = 0.060
ABS_DUMP_SLIP = 0.20
ABS_APPLY_SLIP = 0.10
AIR_APPLY_RATE = 10.0     # fraction/s
AIR_DUMP_RATE = 25.0
POD_PERIOD = 0.004
POD_LAG = 0.002
POD_KP = 8.0              # x (grip torque) per unit slip
POD_KI = 120.0            # x (grip torque) per unit slip per s
BRAKE_GAIN = 1.30         # full driver demand = 1.3 x dry-peak wheel torque (can lock dry)
ROLL_RESIST = 0.007


class AirABS:
    def __init__(self):
        self.mode = "apply"
        self.cmd = 0.0
        self.p = 0.0
        self.next_t = 0.0

    def update(self, t, slip, dt, demand):
        if t >= self.next_t - 1e-12:
            self.next_t += ABS_PERIOD
            if slip > ABS_DUMP_SLIP:
                self.mode = "dump"
            elif slip < ABS_APPLY_SLIP:
                self.mode = "apply"
            else:
                self.mode = "hold"
        if demand <= 0.0:
            self.cmd = 0.0
        elif self.mode == "apply":
            self.cmd = min(demand, self.cmd + AIR_APPLY_RATE * dt)
        elif self.mode == "dump":
            self.cmd = max(0.0, self.cmd - AIR_DUMP_RATE * dt)
        self.p += (self.cmd - self.p) * dt / ABS_LAG
        return self.p


class PodWheel:
    """Slip-ratio tracking: PI brings brake torque up until slip reaches target."""

    def __init__(self):
        self.integ = 0.0
        self.cmd = 0.0
        self.tq = 0.0
        self.next_t = 0.0
        self.limit = None

    def update(self, t, slip, dt, t_ref, t_cap, target, active):
        if not active:
            self.cmd = 0.0
            self.integ = 0.0
        elif t >= self.next_t - 1e-12:
            self.next_t += POD_PERIOD
            err = target - slip           # >0 => room to brake harder
            self.integ += POD_KI * t_ref * err * POD_PERIOD
            self.integ = min(max(self.integ, 0.0), t_cap)
            self.cmd = min(max(self.integ + POD_KP * t_ref * err, 0.0), t_cap)
            if self.limit is not None:
                self.cmd = min(self.cmd, self.limit)
                self.integ = min(self.integ, self.limit)
        self.tq += (self.cmd - self.tq) * dt / POD_LAG
        return self.tq


SCENARIOS = {
    "split_mu_wet_ice": ("wet", "ice"),
    "split_mu_dry_ice": ("dry", "ice"),
    "split_mu_dry_snow": ("dry", "snow"),
    "split_mu_wet_snow": ("wet", "snow"),
    "uniform_wet": ("wet", "wet"),
    "uniform_dry": ("dry", "dry"),
    "uniform_ice": ("ice", "ice"),
}

SERIES_KEYS = ("t", "speed_mph", "accel_ft_s2", "yaw_rate_deg_s", "heading_deg",
               "lateral_offset_ft", "axle2_left_slip", "axle2_right_slip",
               "axle2_left_torque_lbft", "axle2_right_torque_lbft")


def simulate(config, left, right, load, speed_mph, axle2_torque_cap_lbft=None,
             t_max_s=40.0, record_every=10, yaw_limit=True, driver_demand=1.0,
             trace=None):
    if config not in ("baseline", "pod"):
        raise ValueError("config must be baseline or pod")
    sl, sr = surface(left), surface(right)
    veh = build_vehicle(load)
    W = veh["wheels"]
    n = len(W)
    R = GEOM["wheel_radius_ft"]
    m, iz, h = veh["m"], veh["iz"], veh["h"]
    surf = [sl if w["y"] > 0 else sr for w in W]
    dry_peak = SURFACES["dry"]["mu_peak"]
    tb_max = [BRAKE_GAIN * dry_peak * w["fz0"] * R for w in W]

    u = speed_mph * MPH_TO_FTS
    v = r = psi = X = Y = 0.0
    om = [u / R] * n
    air = [AirABS() for _ in range(n)]
    pods = [PodWheel(), PodWheel()]
    fz = [w["fz0"] for w in W]
    total_w = sum(w["fz0"] for w in W)
    sxx = sum(w["fz0"] * w["x"] ** 2 for w in W)
    sx = sum(w["fz0"] * w["x"] for w in W)

    ser = {k: [] for k in SERIES_KEYS}
    peak_slip = [0.0] * n
    peak_yaw = peak_mz = peak_lat = 0.0
    ax_prev = 0.0
    t = 0.0
    dist = 0.0
    stop_t = None
    regen_ftlb = 0.0
    split = abs(sl["mu_peak"] - sr["mu_peak"]) > 1e-9
    steps = int(round(t_max_s / DT))

    for k in range(steps + 1):
        # normal loads (quasi-static longitudinal transfer, linear gradient)
        grad = (-(m * ax_prev * h) - sx) / sxx
        for i, w in enumerate(W):
            fz[i] = max(0.05 * w["fz0"], w["fz0"] * (1.0 + grad * w["x"]))

        Fx = [0.0] * n
        Fy = [0.0] * n
        slip = [0.0] * n
        for i, w in enumerate(W):
            vx = u - r * w["y"]
            vy = v + r * w["x"]
            vref = max(abs(vx), 3.0)
            s = (vx - om[i] * R) / vref
            slip[i] = s
            sf = surf[i]
            mux = mu_long(s, sf)
            fx = -mux * fz[i]
            alpha = math.atan2(vy, max(abs(vx), 3.0))
            mp = 0.95 * sf["mu_peak"]
            muy = mp * math.tanh(sf["c_alpha"] * alpha / mp)
            frac = min(1.0, abs(mux) / sf["mu_peak"])
            lat = math.sqrt(max(0.0, 1.0 - frac * frac))
            lock = min(1.0, max(0.0, (abs(s) - 0.30) / 0.70))
            Fy[i] = -muy * fz[i] * lat * (1.0 - 0.85 * lock)
            Fx[i] = fx

        mz = sum(w["x"] * Fy[i] - w["y"] * Fx[i] for i, w in enumerate(W))
        f_roll = ROLL_RESIST * total_w if u > 0.1 else 0.0
        ax = (sum(Fx) - f_roll) / m + v * r
        ay = sum(Fy) / m - u * r
        r_new = r + (mz / iz) * DT
        v_new = v + ay * DT
        u_new = max(0.0, u + ax * DT)

        Tb = [0.0] * n
        for i, w in enumerate(W):
            vx = u - r * w["y"]
            active = vx > 1.5
            if config == "pod" and i in (4, 5):
                j = i - 4
                grip = 1.10 * surf[i]["mu_peak"] * fz[i] * R
                cap = grip if axle2_torque_cap_lbft is None else min(grip, axle2_torque_cap_lbft)
                t_ref = surf[i]["mu_peak"] * fz[i] * R
                target = min(0.9 * surf[i]["slip_peak"] + 0.02, 0.14)
                Tb[i] = pods[j].update(t, slip[i], DT, t_ref, cap, target,
                                       active and driver_demand > 0) * driver_demand
            else:
                p = air[i].update(t, slip[i], DT, driver_demand if active else 0.0)
                Tb[i] = p * tb_max[i]

        if config == "pod":
            if yaw_limit and split:
                # limit the high-mu axle-2 wheel's brake force to the low-mu
                # wheel's current force plus a band that shrinks as yaw grows
                hi, lo = (4, 5) if sl["mu_peak"] > sr["mu_peak"] else (5, 4)
                yaw_dev = min(1.0, abs(r) / math.radians(1.5) + abs(psi) / math.radians(2.0))
                allowed = 1.0 + 3.0 * (1.0 - yaw_dev)
                lim = (abs(Fx[lo]) * allowed + 50.0) * R
                pods[hi - 4].limit = lim
            regen_ftlb += (Tb[4] * max(om[4], 0.0) + Tb[5] * max(om[5], 0.0)) * DT

        for i, w in enumerate(W):
            wd = (-Tb[i] - Fx[i] * R) / w["iw"]
            om[i] = max(0.0, om[i] + wd * DT)
            if u_new <= 0.0:
                om[i] = 0.0

        if k % record_every == 0 or u_new <= STOP_FTS:
            vals = (t, u / MPH_TO_FTS, ax, math.degrees(r), math.degrees(psi), Y,
                    slip[4], slip[5], Tb[4], Tb[5])
            for key, val in zip(SERIES_KEYS, vals):
                ser[key].append(val)
        if trace is not None and k % record_every == 0:
            trace.append((t, list(slip), list(Tb), list(Fx), list(fz), u, r))
        if u > 5.0 * MPH_TO_FTS:
            for i in range(n):
                peak_slip[i] = max(peak_slip[i], abs(slip[i]))
            peak_yaw = max(peak_yaw, abs(math.degrees(r)))
            peak_mz = max(peak_mz, abs(mz))
        peak_lat = max(peak_lat, abs(Y))

        psi += r_new * DT
        X += (u_new * math.cos(psi) - v_new * math.sin(psi)) * DT
        Y += (u_new * math.sin(psi) + v_new * math.cos(psi)) * DT
        dist += u * DT
        u, v, r = u_new, v_new, r_new
        ax_prev = ax
        t += DT
        if u <= STOP_FTS:
            stop_t = t
            break

    summ = {
        "config": config,
        "stopped": stop_t is not None,
        "stop_time_s": stop_t,
        "stopping_distance_ft": dist,
        "peak_slip_axle2_left": peak_slip[4],
        "peak_slip_axle2_right": peak_slip[5],
        "peak_slip_axle2": max(peak_slip[4], peak_slip[5]),
        "peak_slip_any_wheel": max(peak_slip),
        "peak_yaw_rate_deg_s": peak_yaw,
        "peak_yaw_moment_lbft": peak_mz,
        "final_heading_deg": math.degrees(psi),
        "peak_lateral_offset_ft": peak_lat,
        "mean_decel_ft_s2": (speed_mph * MPH_TO_FTS / stop_t) if stop_t else None,
    }
    if config == "pod":
        summ["axle2_brake_energy_ft_lb"] = regen_ftlb
    return {"summary": summ, "series": ser}


def run_compare(scenario="split_mu_wet_ice", load="light", speed_mph=45.0,
                left=None, right=None, axle2_torque_cap_lbft=None, t_max_s=40.0,
                record_every=10, yaw_limit=True):
    if (left is None or right is None):
        if scenario not in SCENARIOS:
            raise ValueError("unknown scenario %r" % (scenario,))
        left, right = SCENARIOS[scenario]
    out = {c: simulate(c, left, right, load, speed_mph, axle2_torque_cap_lbft,
                       t_max_s, record_every, yaw_limit) for c in ("baseline", "pod")}
    b, p = out["baseline"]["summary"], out["pod"]["summary"]

    def red(key):
        return None if not b[key] else 100.0 * (b[key] - p[key]) / b[key]

    return {
        "scenario": scenario,
        "surface_left": surface(left)["label"],
        "surface_right": surface(right)["label"],
        "load": load,
        "speed_mph": speed_mph,
        "yaw_limit": yaw_limit,
        "axle2_torque_cap_lbft": axle2_torque_cap_lbft,
        "axle2_torque_cap_note": ("Scenario input (unlocked) - no hardware spec claimed"
                                  if axle2_torque_cap_lbft is not None else
                                  "None (tire-grip limited only; no hardware spec claimed)"),
        "static_loads_lb": static_loads(load),
        "architecture": {
            "axle1": "diesel drive axle, air brakes",
            "axle2": "two snap-on wheel-end drive units (Power Pods), one per wheel; Tesla Semi/Plaid torque-axle density analog only",
            "baseline_control": "air ABS ~20 Hz cycle, ~60 ms valve lag, no per-wheel torque vectoring",
            "pod_control": "axle 2 per-wheel torque, 4 ms (250 Hz) traction loop, 2 ms inverter response"
                           + (", friction-demand yaw-moment limiter ON" if yaw_limit else ", yaw limiter OFF"),
            "inverter_pwm": "tens of kHz switching frequency (not a slip-update rate)",
            "integration_step_s": DT,
        },
        "baseline": out["baseline"],
        "pod": out["pod"],
        "comparison": {
            "peak_slip_axle2_reduction_pct": red("peak_slip_axle2"),
            "peak_yaw_rate_reduction_pct": red("peak_yaw_rate_deg_s"),
            "stopping_distance_change_ft": p["stopping_distance_ft"] - b["stopping_distance_ft"],
        },
        "soc_pct": None,
        "soc_display": "\u2014",
    }


def _f(x):
    return "did not stop" if x is None else "%.3f" % x


def main(argv=None):
    ap = argparse.ArgumentParser(description="Power Pod split-mu traction & yaw simulator")
    ap.add_argument("--scenario", default="split_mu_wet_ice", choices=sorted(SCENARIOS))
    ap.add_argument("--left", default=None)
    ap.add_argument("--right", default=None)
    ap.add_argument("--load", default="light", choices=sorted(LOADS))
    ap.add_argument("--speed-mph", type=float, default=45.0)
    ap.add_argument("--axle2-torque-cap-lbft", type=float, default=None,
                    help="Scenario input (unlocked). Default None = tire-grip limited.")
    ap.add_argument("--no-yaw-limit", action="store_true",
                    help="disable pod friction-demand yaw-moment limiter (pure per-wheel slip control)")
    ap.add_argument("--t-max-s", type=float, default=40.0)
    ap.add_argument("--record-every", type=int, default=10)
    ap.add_argument("--json", action="store_true")
    ap.add_argument("--summary-only", action="store_true")
    a = ap.parse_args(argv)
    res = run_compare(a.scenario, a.load, a.speed_mph, a.left, a.right,
                      a.axle2_torque_cap_lbft, a.t_max_s, a.record_every, not a.no_yaw_limit)
    if a.summary_only:
        for c in ("baseline", "pod"):
            res[c] = {"summary": res[c]["summary"]}
    if a.json:
        json.dump(res, sys.stdout, indent=2)
        print()
        return 0
    print("Scenario %s: L=%s  R=%s  load=%s  v0=%g mph  yaw_limit=%s" % (
        res["scenario"], res["surface_left"], res["surface_right"], res["load"],
        res["speed_mph"], res["yaw_limit"]))
    st = res["static_loads_lb"]
    print("Static axle-2 normal load: L %.0f lb, R %.0f lb (combo %.0f lb; scenario assumption)" % (
        st["axle2_left_lb"], st["axle2_right_lb"], st["combo_lb"]))
    print("Axle-2 torque cap: %s" % res["axle2_torque_cap_note"])
    print("%-30s %15s %15s" % ("metric", "Diesel+AirABS", "Diesel+Pods"))
    for key in ("stop_time_s", "stopping_distance_ft", "peak_slip_axle2_left",
                "peak_slip_axle2_right", "peak_slip_any_wheel", "peak_yaw_rate_deg_s",
                "peak_yaw_moment_lbft", "final_heading_deg", "peak_lateral_offset_ft"):
        print("%-30s %15s %15s" % (key, _f(res["baseline"]["summary"][key]),
                                   _f(res["pod"]["summary"][key])))
    for k2, v2 in res["comparison"].items():
        print("%-40s %s" % (k2, "n/a" if v2 is None else "%.1f" % v2))
    print("SOC: \u2014 (no BMS/module log frame)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
