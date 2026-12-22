"""24-hour hourly bidirectional powerpack equalization and energy balance.

Nodes: 480 VAC warehouse bus (wall-pack lighting + warehouse AC drop), rooftop PV,
building powerpack bank (Powerpack 2 4HR analogs: 55 kW / 66 A per unit, 960 VDC max),
loaded bays (powerpacks <-> pad <-> trailer modules, bidirectional), idle bays with
trailer-skin PV feeding trailer modules directly (pad stays dark).

Dispatch each hour (documented heuristic, not an optimizer):
  1. Rooftop PV serves wall packs first; surplus charges the building bank.
  2. Remaining PV surplus equalizes out to loaded trailers (if trailers have room).
  3. Wall-pack deficit is covered by bank discharge, then by the warehouse AC drop
     (AC drop serves building lighting only; it never charges the fleet).
  4. Fleet demand: loaded trailers below target SOC are charged from the bank
     (powerpacks -> pad -> trailer modules).
  5. Loaded trailers above target SOC backfeed the bank (trailer -> pad -> powerpacks).
  6. Skin PV on idle/loaded trailers charges that trailer's modules, pad idle or not.
All power limits are enforced; SOC stays inside [soc_min, soc_max].
"""
from __future__ import annotations

import datetime as _dt
from dataclasses import dataclass, field
from typing import Dict, List, Optional

from .analogs import (DFW_NODE_BANK_MWH, POWERPACK_2_4HR_A, POWERPACK_2_4HR_KW,
                      POWERPACK_2_4HR_VDC_MAX)
from .pv_and_wallpacks import (PVArray, SEASON_DATES, TrailerSkinPV, WallPackLighting,
                               hourly_profile, sun_events)

STAND_IN = "TEST STAND-IN / SPEC PARAM"


def unit_power_limit_kw() -> float:
    """Per Powerpack 2 4HR analog: min(55 kW, 66 A * 960 VDC max)."""
    by_current = POWERPACK_2_4HR_A.value * POWERPACK_2_4HR_VDC_MAX.value / 1000.0
    return min(POWERPACK_2_4HR_KW.value, by_current)


@dataclass
class BankConfig:
    energy_mwh: float = DFW_NODE_BANK_MWH.value      # 22.0 MWh EST
    energy_label: str = "EST"
    unit_count: Optional[int] = None                 # if None, ceil(energy / unit_energy)
    unit_energy_kwh: Optional[float] = None           # TEST STAND-IN (unit kWh not in analog list)
    power_kw: Optional[float] = None                 # override; else unit_count * per-unit limit
    soc_init: float = 0.5
    soc_min: float = 0.10
    soc_max: float = 0.95
    eta_charge: float = 0.95                         # TEST STAND-IN one-way efficiency
    eta_discharge: float = 0.95                      # TEST STAND-IN

    def resolved_units(self) -> Optional[int]:
        if self.unit_count is not None:
            return self.unit_count
        if self.unit_energy_kwh:
            import math
            return int(math.ceil(self.energy_mwh * 1000.0 / self.unit_energy_kwh))
        return None

    def resolved_power_kw(self) -> float:
        if self.power_kw is not None:
            return self.power_kw
        u = self.resolved_units()
        if u is None:
            raise ValueError("bank power needs unit_count, unit_energy_kwh, or power_kw (TEST STAND-IN)")
        return u * unit_power_limit_kw()


@dataclass
class FleetConfig:
    loaded_bays: int = 0                 # bays CONDUCTING (both feet closed etc.)
    idle_trailers_with_skin: int = 0     # spotted trailers whose pad bay is IDLE but skin PV works
    trailer_pack_kwh: float = 548.0      # CARB Semi-class standard pack, PUBLISHED ANALOG
    trailer_soc_init: float = 0.4
    trailer_soc_target: float = 0.8
    trailer_max_charge_kw: float = 0.0   # per loaded bay, TEST STAND-IN (pad amps SPEC pending)
    per_bay_pad_limit_kw: float = 0.0    # per loaded bay pad throughput, TEST STAND-IN
    eta_pad: float = 0.98                # TEST STAND-IN pad path efficiency (contacts + jumper)
    skin: Optional[TrailerSkinPV] = None
    skin_on_loaded: bool = True


@dataclass
class DayScenario:
    season: str
    date: _dt.date
    ambient_f_day: float
    ambient_f_night: float
    roof: PVArray
    wallpacks: WallPackLighting
    bank: BankConfig
    fleet: FleetConfig
    ac_drop_limit_kw: Optional[float] = None   # warehouse AC drop capacity for building loads
    label: str = STAND_IN


def ambient_f(hour_mid: float, day_f: float, night_f: float) -> float:
    """Simple diurnal EST profile: sinusoid, min near 05:00, max near 15:00 clock."""
    import math
    mid = (day_f + night_f) / 2.0
    amp = (day_f - night_f) / 2.0
    return mid - amp * math.cos(2 * math.pi * (hour_mid - 5.0) / 24.0)


def simulate_day(s: DayScenario) -> Dict:
    d = s.date
    roof_kw = hourly_profile(d, lambda h: s.roof.ac_or_dc_kw(h, d, ambient_f(h, s.ambient_f_day, s.ambient_f_night))["kw"])
    wp_kw = hourly_profile(d, lambda h: s.wallpacks.load_kw(h, d))
    skin_kw = ([0.0] * 24 if s.fleet.skin is None else
               hourly_profile(d, lambda h: s.fleet.skin.kw(h, d, ambient_f(h, s.ambient_f_day, s.ambient_f_night))))

    b = s.bank
    f = s.fleet
    cap = b.energy_mwh * 1000.0
    p_bank_max = b.resolved_power_kw()
    e_bank = b.soc_init * cap
    n_loaded = f.loaded_bays
    n_skin = f.idle_trailers_with_skin + (n_loaded if f.skin_on_loaded else 0)
    e_tr = [f.trailer_soc_init * f.trailer_pack_kwh] * max(n_loaded, 0)
    e_idle_modules = 0.0  # energy delivered by skin PV into idle-trailer modules
    per_bay_kw = min(f.trailer_max_charge_kw, f.per_bay_pad_limit_kw)

    rows: List[Dict] = []
    tot = {k: 0.0 for k in ("roof_kwh", "skin_kwh", "ac_kwh", "wallpack_kwh", "losses_kwh",
                            "curtailed_kwh", "pv_to_bank_kwh", "pv_to_trailers_kwh",
                            "bank_to_trailers_kwh", "trailers_to_bank_kwh", "bank_to_wallpack_kwh",
                            "ac_to_wallpack_kwh", "pv_to_wallpack_kwh", "skin_idle_kwh",
                            "fleet_charge_shortfall_kwh", "unserved_wallpack_kwh")}
    e_bank_0 = e_bank
    e_tr_0 = sum(e_tr)
    max_balance_err = 0.0

    for h in range(24):
        dt_h = 1.0
        pv = roof_kw[h] * dt_h
        load = wp_kw[h] * dt_h
        skin = skin_kw[h] * dt_h
        losses = 0.0
        curtailed = 0.0
        ac = 0.0
        e_bank_start = e_bank
        e_tr_start = sum(e_tr)
        idle_start = e_idle_modules

        # 1. PV -> wall packs
        pv_to_load = min(pv, load)
        pv_left = pv - pv_to_load
        load_left = load - pv_to_load

        # 2. PV surplus -> bank
        room_bank_in = max(0.0, (b.soc_max * cap - e_bank) / b.eta_charge)
        pv_to_bank = min(pv_left, p_bank_max * dt_h, room_bank_in)
        e_bank += pv_to_bank * b.eta_charge
        losses += pv_to_bank * (1 - b.eta_charge)
        pv_left -= pv_to_bank

        # 3. wall-pack deficit -> bank discharge
        avail_bank_out = max(0.0, (e_bank - b.soc_min * cap) * b.eta_discharge)
        bank_to_load = min(load_left, p_bank_max * dt_h - pv_to_bank, avail_bank_out)
        bank_to_load = max(0.0, bank_to_load)
        e_bank -= bank_to_load / b.eta_discharge
        losses += bank_to_load * (1 / b.eta_discharge - 1)
        load_left -= bank_to_load

        # 4. remaining wall-pack load -> warehouse AC drop (building only)
        ac_cap = float("inf") if s.ac_drop_limit_kw is None else s.ac_drop_limit_kw * dt_h
        ac_to_load = min(load_left, ac_cap)
        ac += ac_to_load
        load_left -= ac_to_load
        unserved = load_left

        # 5. loaded-bay equalization
        bank_used_h = pv_to_bank + bank_to_load
        pad_cap_total = n_loaded * per_bay_kw * dt_h
        target_e = f.trailer_soc_target * f.trailer_pack_kwh
        # trailer-side demand (energy into trailer) for trailers below target
        demand = sum(max(0.0, target_e - x) for x in e_tr)
        bank_to_tr = 0.0
        pv_to_tr = 0.0
        tr_to_bank = 0.0
        if demand > 0 and n_loaded > 0:
            # remaining PV surplus first (through bank bus -> pad), then bank
            pad_left = pad_cap_total
            if pv_left > 0:
                # PV -> pad -> trailer: pad loss only
                deliverable = min(pv_left * f.eta_pad, demand, pad_left * f.eta_pad)
                src = deliverable / f.eta_pad
                pv_to_tr = src
                pv_left -= src
                losses += src - deliverable
                pad_left -= src
                _add_to_trailers(e_tr, deliverable, target_e, f.trailer_pack_kwh * b.soc_max)
                demand -= deliverable
            if demand > 0 and pad_left > 0:
                avail = max(0.0, (e_bank - b.soc_min * cap) * b.eta_discharge)
                head = max(0.0, p_bank_max * dt_h - bank_used_h)
                src = min(avail, head, pad_left, demand / (b.eta_discharge * f.eta_pad))
                out_of_bank = src * b.eta_discharge
                delivered = out_of_bank * f.eta_pad
                e_bank -= src
                losses += (src - out_of_bank) + (out_of_bank - delivered)
                bank_to_tr = src
                bank_used_h += src
                _add_to_trailers(e_tr, delivered, target_e, f.trailer_pack_kwh * b.soc_max)
                demand -= delivered
        elif n_loaded > 0:
            # trailers at/above target: backfeed to bank if bank has room
            surplus_tr = sum(max(0.0, x - target_e) for x in e_tr)
            room = max(0.0, (b.soc_max * cap - e_bank) / b.eta_charge)
            head = max(0.0, p_bank_max * dt_h - bank_used_h)
            delivered_to_bank = min(surplus_tr * f.eta_pad * b.eta_charge, room * b.eta_charge,
                                    head, pad_cap_total * f.eta_pad * b.eta_charge)
            if delivered_to_bank > 0:
                drawn = delivered_to_bank / (f.eta_pad * b.eta_charge)
                _take_from_trailers(e_tr, drawn, target_e)
                e_bank += delivered_to_bank
                losses += drawn - delivered_to_bank
                tr_to_bank = drawn
        shortfall = sum(max(0.0, target_e - x) for x in e_tr)

        # 6. skin PV -> trailer modules (works with pad IDLE)
        skin_total = n_skin * skin
        skin_idle = f.idle_trailers_with_skin * skin
        # loaded trailers' skin goes into their own modules (room permitting)
        if f.skin_on_loaded and n_loaded > 0 and skin > 0:
            for i in range(n_loaded):
                room_i = max(0.0, b.soc_max * f.trailer_pack_kwh - e_tr[i])
                add = min(skin, room_i)
                e_tr[i] += add
                curtailed += skin - add
        e_idle_modules += skin_idle

        curtailed += pv_left

        # hourly conservation: in = out + stored change + losses + curtailed + unserved?
        e_in = pv + skin_total + ac
        e_out = (pv_to_load + bank_to_load + ac_to_load)
        d_stored = (e_bank - e_bank_start) + (sum(e_tr) - e_tr_start) + (e_idle_modules - idle_start)
        err = e_in - e_out - d_stored - losses - curtailed
        max_balance_err = max(max_balance_err, abs(err))

        for k, v in (("roof_kwh", pv), ("skin_kwh", skin_total), ("ac_kwh", ac),
                     ("wallpack_kwh", pv_to_load + bank_to_load + ac_to_load), ("losses_kwh", losses),
                     ("curtailed_kwh", curtailed), ("pv_to_bank_kwh", pv_to_bank),
                     ("pv_to_trailers_kwh", pv_to_tr), ("bank_to_trailers_kwh", bank_to_tr),
                     ("trailers_to_bank_kwh", tr_to_bank), ("bank_to_wallpack_kwh", bank_to_load),
                     ("ac_to_wallpack_kwh", ac_to_load), ("pv_to_wallpack_kwh", pv_to_load),
                     ("skin_idle_kwh", skin_idle), ("unserved_wallpack_kwh", unserved)):
            tot[k] += v
        rows.append({
            "hour": h, "roof_pv_kw": roof_kw[h], "wallpack_kw": wp_kw[h], "skin_pv_kw_each": skin_kw[h],
            "pv_to_bank_kwh": pv_to_bank, "bank_to_wallpack_kwh": bank_to_load, "ac_kwh": ac,
            "pv_to_trailers_kwh": pv_to_tr, "bank_to_trailers_kwh": bank_to_tr,
            "trailers_to_bank_kwh": tr_to_bank, "losses_kwh": losses, "curtailed_kwh": curtailed,
            "bank_soc": e_bank / cap,
            "trailer_soc_avg": (sum(e_tr) / len(e_tr) / f.trailer_pack_kwh) if e_tr else None,
            "balance_err_kwh": err,
        })
    tot["fleet_charge_shortfall_kwh"] = sum(max(0.0, f.trailer_soc_target * f.trailer_pack_kwh - x) for x in e_tr)

    d_bank = e_bank - e_bank_0
    d_tr = sum(e_tr) - e_tr_0
    d_idle = e_idle_modules
    e_in = tot["roof_kwh"] + tot["skin_kwh"] + tot["ac_kwh"]
    e_out = tot["wallpack_kwh"] + tot["losses_kwh"] + tot["curtailed_kwh"] + tot["unserved_wallpack_kwh"]
    residual = e_in - e_out - (d_bank + d_tr + d_idle)

    fleet_need = n_loaded * max(0.0, (f.trailer_soc_target - f.trailer_soc_init)) * f.trailer_pack_kwh
    delivered_to_fleet_pad = tot["pv_to_trailers_kwh"] + tot["bank_to_trailers_kwh"]
    ev = sun_events(d)
    summary = {
        "season": s.season, "date": d.isoformat(), "label": s.label,
        "sunrise_clock_h": ev["sunrise_clock_h"], "sunset_clock_h": ev["sunset_clock_h"],
        "day_length_h": ev["day_length_h"],
        "roof_kw_dc": s.roof.rated_kw_dc(),
        "roof_peak_kw": max(roof_kw),
        "bank_units": b.resolved_units(), "bank_power_kw": p_bank_max,
        "bank_energy_mwh": b.energy_mwh, "bank_energy_label": b.energy_label,
        "bank_soc_start": b.soc_init, "bank_soc_end": e_bank / cap,
        "bank_soc_min": min(r["bank_soc"] for r in rows), "bank_soc_max": max(r["bank_soc"] for r in rows),
        "trailer_soc_end_avg": (sum(e_tr) / len(e_tr) / f.trailer_pack_kwh) if e_tr else None,
        "fleet_need_kwh": fleet_need,
        "fleet_need_covered_by_ac_drop_kwh": 0.0,
        "pad_equalize_source_kwh": delivered_to_fleet_pad,
        "wallpack_kwh": tot["wallpack_kwh"],
        "wallpack_peak_kw": max(wp_kw),
        "delta_bank_kwh": d_bank, "delta_trailers_kwh": d_tr, "skin_idle_modules_kwh": d_idle,
        "energy_in_kwh": e_in, "energy_out_kwh": e_out, "delta_stored_kwh": d_bank + d_tr + d_idle,
        "conservation_residual_kwh": residual,
        "max_hourly_balance_err_kwh": max_balance_err,
        "conservation_ok": abs(residual) < 1e-6 and max_balance_err < 1e-6,
        **tot,
    }
    ac_alone_covers = 0.0  # by spec: warehouse AC drop cannot charge the fleet
    summary["ac_drop_alone_can_charge_fleet"] = False
    if fleet_need > 0:
        summary["fleet_need_covered_frac"] = min(1.0, (fleet_need - summary["fleet_charge_shortfall_kwh"]) / fleet_need)
    else:
        summary["fleet_need_covered_frac"] = None
    summary["ac_alone_fleet_coverage_kwh"] = ac_alone_covers
    return {"summary": summary, "hours": rows}


def _add_to_trailers(e_tr: List[float], amount: float, target: float, ceiling: float) -> None:
    """Spread delivered energy over trailers below target (equalize toward target)."""
    left = amount
    for _ in range(2):
        below = [i for i, x in enumerate(e_tr) if x < target - 1e-12]
        if not below or left <= 1e-15:
            break
        share = left / len(below)
        for i in below:
            add = min(share, target - e_tr[i])
            e_tr[i] += add
            left -= add
    if left > 1e-12:  # above target only if caller allowed; keep within ceiling
        for i in range(len(e_tr)):
            add = min(left, max(0.0, ceiling - e_tr[i]))
            e_tr[i] += add
            left -= add
    if left > 1e-9:
        raise AssertionError(f"trailer allocation leftover {left}")


def _take_from_trailers(e_tr: List[float], amount: float, floor: float) -> None:
    left = amount
    for _ in range(2):
        above = [i for i, x in enumerate(e_tr) if x > floor + 1e-12]
        if not above or left <= 1e-15:
            break
        share = left / len(above)
        for i in above:
            take = min(share, e_tr[i] - floor)
            e_tr[i] -= take
            left -= take
    if left > 1e-9:
        raise AssertionError(f"trailer backfeed leftover {left}")
