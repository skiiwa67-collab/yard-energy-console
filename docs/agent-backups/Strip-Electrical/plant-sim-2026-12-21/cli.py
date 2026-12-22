#!/usr/bin/env python3
"""DFW Node warehouse plant & Bay-62 parametric power-flow tool -- CLI.

  python3 cli.py bay62-check
  python3 cli.py lateral-sweep [--bus-vdc V ...]
  python3 cli.py day-sim --season summer|winter [--hourly]
  python3 cli.py analogs

US units only. Inputs are TEST STAND-IN / SPEC PARAM unless labeled ANALOG or EST.
"""
from __future__ import annotations

import argparse
import json
import sys

from plant_sim import analogs
from plant_sim.bay62_state import bay62_interlock_matrix, isolation_check, tape_checklist
from plant_sim.dc_lateral import (format_sweep, laterals_needed_for_doors, max_bays_per_lateral,
                                 sensitivity_sweep, solve_lateral)
from plant_sim.equalize import simulate_day
from plant_sim.pv_and_wallpacks import three_phase_line_current_a
from plant_sim.scenarios import SAMPLE, sample_day


def hhmm(h: float) -> str:
    m = int(round(h * 60))
    return f"{m // 60:02d}:{m % 60:02d}"


def cmd_bay62(args) -> int:
    print("BAY-62 FIRST-BELIEVER CHECK (one cassette + one lateral + bay 62)")
    print("Lamp states on their own non-HV loop: CONDUCTING green | IDLE dim | WORN amber | FAULT red")
    print()
    print(f"{'case':<38}{'state':<12}{'lamp':<7}{'pad W?':<8}{'skin PV->modules kW'}")
    for c in bay62_interlock_matrix():
        print(f"{c['case']:<38}{c['state']:<12}{c['lamp_color']:<7}{('yes' if c['watts_may_flow'] else 'no'):<8}"
              f"{c['skin_pv_to_modules_kw']:.2f}   ({'; '.join(c['reasons'])})")
    print()
    for kind in ("FAULT", "WORN"):
        r = isolation_check(fault_kind=kind)
        print(f"Isolation, bay 62 {kind}: before {r['before']} -> after {r['after']}; "
              f"neighbors conducting: {r['neighbors_conducting']}; 201-door run (EST): "
              f"{r['full_run_conducting']}/{r['full_run_doors']} still conducting; PASS={r['pass']}")
    print()
    print("BAY-62 BENCH/FIELD TAPE CHECKLIST (GEN1-PAD-SPEC.md 'Not yet' -- 8 unmeasured SPEC items)")
    for t in tape_checklist():
        print(f"  {t['n']}. {t['item']} [{t['unit']}] -- {t['task']} -- {t['status']}")
    print()
    print(analogs.spec_pending_table())
    return 0


def cmd_lateral(args) -> int:
    p = analogs.LateralSpecInputs(
        bus_vdc=args.bus_vdc, per_bay_amps=args.per_bay_amps, bus_ohm_per_kft=args.bus_ohm_per_kft,
        bay_pitch_ft=args.bay_pitch_ft, max_vdrop_pct=args.max_vdrop_pct,
        lateral_ampacity_a=args.lateral_ampacity_a, round_trip=not args.one_way)
    print("DC CASSETTE-BUS / LATERAL ENVELOPE -- PARAMETRIC, NOT A LOCKED SPEC")
    print("Base inputs (TEST STAND-IN / SPEC PARAM): "
          f"bus {p.bus_vdc:g} VDC, per-bay {p.per_bay_amps:g} A, bus {p.bus_ohm_per_kft:g} ohm/kft, "
          f"bay pitch {p.bay_pitch_ft:g} ft, max drop {p.max_vdrop_pct:g} %, lateral ampacity "
          f"{p.lateral_ampacity_a:g} A, {'round trip (out+return)' if p.round_trip else 'one way'}")
    print("Note: bus VDC stand-in sits in the 960 VDC max PUBLISHED ANALOG class; pad V/A/AWG/spacing are SPEC pending.")
    env = max_bays_per_lateral(p)
    a = env.at_limit
    print(f"Max bays per lateral span: {env.max_bays_per_lateral} (by voltage drop {env.max_bays_by_vdrop}, "
          f"by ampacity {env.max_bays_by_ampacity}; limiting: {env.limiting})")
    print(f"At limit: span {a.n_bays * p.bay_pitch_ft:.1f} ft, V drop {a.v_drop_v:.2f} V ({a.v_drop_pct:.3f} %), "
          f"I^2R loss {a.line_loss_kw:.3f} kW, feed current {a.feed_amps:.1f} A, delivered {a.delivered_kw:.1f} kW")
    doors = int(analogs.DFW_NODE_DOORS.value)
    for feed in ("end", "center"):
        n = laterals_needed_for_doors(doors, env.max_bays_per_lateral, feed)
        print(f"Roll-up for {doors} doors (EST), {feed}-fed laterals: {n} laterals (EST, parametric)")
    print()
    print(f"{'N bays':>7}{'Vdrop V':>10}{'Vdrop %':>9}{'loss kW':>9}{'feed A':>8}")
    for n in range(1, max(env.max_bays_by_vdrop, env.max_bays_by_ampacity) + 3):
        r = solve_lateral(p, n)
        flag = "" if (r.v_drop_pct <= p.max_vdrop_pct and r.feed_amps <= p.lateral_ampacity_a) else "  <- over limit"
        print(f"{n:>7d}{r.v_drop_v:>10.2f}{r.v_drop_pct:>9.3f}{r.line_loss_kw:>9.3f}{r.feed_amps:>8.1f}{flag}")
    print()
    sweep = {
        "per_bay_amps": args.sweep_amps,
        "bus_ohm_per_kft": args.sweep_ohm,
        "bay_pitch_ft": args.sweep_pitch,
        "lateral_ampacity_a": args.sweep_ampacity,
        "max_vdrop_pct": args.sweep_vdrop,
    }
    print(format_sweep(sensitivity_sweep(p, sweep)))
    return 0


def cmd_day(args) -> int:
    s = sample_day(args.season)
    res = simulate_day(s)
    m = res["summary"]
    print(f"24-HOUR FORT WORTH (LOOP 820, 32.8 deg N) WAREHOUSE + EQUALIZE SIM -- {args.season.upper()} "
          f"({m['date']})  [{m['label']}; clear-sky EST]")
    print(f"Sunrise {hhmm(m['sunrise_clock_h'])} / sunset {hhmm(m['sunset_clock_h'])} US Central standard time, "
          f"day length {m['day_length_h']:.2f} h")
    print(f"Rooftop PV {SAMPLE['roof_area_sqft']:,.0f} sq ft -> {m['roof_kw_dc']:,.1f} kW_dc (TEST STAND-IN area/eff); "
          f"peak {m['roof_peak_kw']:,.1f} kW; day energy {m['roof_kwh']:,.1f} kWh")
    wp_a = three_phase_line_current_a(m["wallpack_peak_kw"], 480.0, s.wallpacks.power_factor)
    print(f"Wall packs: {s.wallpacks.fixture_count} x {s.wallpacks.watts_per_fixture:g} W = {m['wallpack_peak_kw']:.2f} kW "
          f"on 480 VAC 3-phase, PF {s.wallpacks.power_factor:g} -> I_L {wp_a:.2f} A; dusk-to-dawn energy "
          f"{m['wallpack_kwh']:.1f} kWh (PV {m['pv_to_wallpack_kwh']:.1f} / bank {m['bank_to_wallpack_kwh']:.1f} / "
          f"AC drop {m['ac_to_wallpack_kwh']:.1f} kWh)")
    print(f"Building bank {m['bank_energy_mwh']:.1f} MWh ({m['bank_energy_label']}), {m['bank_units']} Powerpack 2 4HR "
          f"analogs (unit kWh TEST STAND-IN), power limit {m['bank_power_kw']:,.0f} kW (55 kW / 66 A / 960 VDC ANALOG per unit)")
    print(f"Bank SOC start {m['bank_soc_start']:.3f}, min {m['bank_soc_min']:.3f}, max {m['bank_soc_max']:.3f}, "
          f"end {m['bank_soc_end']:.3f}; net bank change {m['delta_bank_kwh']:+,.1f} kWh")
    f = s.fleet
    print(f"Loaded bays {f.loaded_bays} (TEST STAND-IN), trailer pack {f.trailer_pack_kwh:g} kWh (CARB Semi-class PUBLISHED ANALOG), "
          f"per-bay pad limit {f.per_bay_pad_limit_kw:g} kW (TEST STAND-IN; pad amps SPEC pending)")
    print(f"Fleet need to target SOC {f.trailer_soc_target:.2f}: {m['fleet_need_kwh']:,.1f} kWh; trailer SOC end avg "
          f"{m['trailer_soc_end_avg']:.3f}; shortfall {m['fleet_charge_shortfall_kwh']:,.1f} kWh")
    print(f"Pad equalize: bank -> trailers {m['bank_to_trailers_kwh']:,.1f} kWh (bank side); trailers -> bank backfeed "
          f"{m['trailers_to_bank_kwh']:,.1f} kWh (trailer side); PV direct -> trailers {m['pv_to_trailers_kwh']:,.1f} kWh")
    print(f"Trailer-skin PV total {m['skin_kwh']:,.1f} kWh, of which idle-bay trailers (pad IDLE) "
          f"{m['skin_idle_kwh']:,.1f} kWh into their modules")
    print(f"FLAG: warehouse AC drop alone cannot charge the fleet -> covers {m['fleet_need_covered_by_ac_drop_kwh']:.1f} kWh. "
          f"Rooftop PV + building bank + loaded-bay equalize covered "
          f"{(m['fleet_need_covered_frac'] or 0) * 100:.1f} % of fleet need.")
    print(f"Losses {m['losses_kwh']:,.1f} kWh; curtailed {m['curtailed_kwh']:,.1f} kWh; unserved wall-pack "
          f"{m['unserved_wallpack_kwh']:.1f} kWh")
    print(f"CONSERVATION: in {m['energy_in_kwh']:,.3f} - out {m['energy_out_kwh']:,.3f} - dStored "
          f"{(m['delta_bank_kwh'] + m['delta_trailers_kwh'] + m['skin_idle_modules_kwh']):,.3f} - losses "
          f"{m['losses_kwh']:,.3f} - curtailed {m['curtailed_kwh']:,.3f} = residual "
          f"{m['conservation_residual_kwh']:.3e} kWh (out = wall packs + losses + curtailed); max hourly |err| "
          f"{m['max_hourly_balance_err_kwh']:.3e} kWh; "
          f"OK(<1e-6) = {m['conservation_ok']}")
    if args.hourly:
        print()
        print(f"{'h':>3}{'roof kW':>9}{'wp kW':>7}{'skin kW':>9}{'bank>tr':>9}{'tr>bank':>9}{'SOC bank':>10}{'SOC trl':>9}")
        for x in res["hours"]:
            print(f"{x['hour']:>3d}{x['roof_pv_kw']:>9.1f}{x['wallpack_kw']:>7.2f}{x['skin_pv_kw_each']:>9.2f}"
                  f"{x['bank_to_trailers_kwh']:>9.1f}{x['trailers_to_bank_kwh']:>9.1f}{x['bank_soc']:>10.3f}"
                  f"{(x['trailer_soc_avg'] or 0):>9.3f}")
    if args.json:
        print(json.dumps(m, indent=1, default=float))
    return 0 if m["conservation_ok"] else 1


def cmd_analogs(args) -> int:
    print("PUBLISHED ANALOGS / EST VALUES")
    print(analogs.analogs_table())
    print()
    print(analogs.spec_pending_table())
    return 0


def build_parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("bay62-check", help="Bay-62 interlock verification + 8-item tape checklist").set_defaults(fn=cmd_bay62)
    lp = sub.add_parser("lateral-sweep", help="parametric DC lateral envelope table (US units)")
    lp.add_argument("--bus-vdc", type=float, default=960.0, help="TEST STAND-IN bus VDC (960 = Powerpack 2 4HR max ANALOG)")
    lp.add_argument("--per-bay-amps", type=float, default=50.0, help="TEST STAND-IN A per loaded bay")
    lp.add_argument("--bus-ohm-per-kft", type=float, default=0.05, help="TEST STAND-IN cassette bus ohm/kft")
    lp.add_argument("--bay-pitch-ft", type=float, default=12.0, help="TEST STAND-IN bay pitch ft")
    lp.add_argument("--max-vdrop-pct", type=float, default=3.0, help="TEST STAND-IN voltage-drop limit %%")
    lp.add_argument("--lateral-ampacity-a", type=float, default=600.0, help="TEST STAND-IN lateral ampacity A")
    lp.add_argument("--one-way", action="store_true", help="count one conductor only (default round trip)")
    lp.add_argument("--sweep-amps", type=float, nargs="+", default=[25.0, 50.0, 66.0])
    lp.add_argument("--sweep-ohm", type=float, nargs="+", default=[0.025, 0.05, 0.1])
    lp.add_argument("--sweep-pitch", type=float, nargs="+", default=[10.0, 12.0, 14.0])
    lp.add_argument("--sweep-ampacity", type=float, nargs="+", default=[300.0, 600.0, 900.0])
    lp.add_argument("--sweep-vdrop", type=float, nargs="+", default=[2.0, 3.0, 5.0])
    lp.set_defaults(fn=cmd_lateral)
    dp = sub.add_parser("day-sim", help="24-hour Fort Worth warehouse + equalize simulation")
    dp.add_argument("--season", choices=["summer", "winter"], default="summer")
    dp.add_argument("--hourly", action="store_true")
    dp.add_argument("--json", action="store_true")
    dp.set_defaults(fn=cmd_day)
    sub.add_parser("analogs", help="list labeled analogs and SPEC-pending items").set_defaults(fn=cmd_analogs)
    return ap


def main(argv=None) -> int:
    args = build_parser().parse_args(argv)
    return args.fn(args)


if __name__ == "__main__":
    sys.exit(main())
