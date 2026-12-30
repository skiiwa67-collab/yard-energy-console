#!/usr/bin/env python3
"""
DFW P&D duty-cycle and cube/weight-tax break-even analyzer (stdlib only).

Grounding: HYBRID-MPG.txt (Christopher Olsen, 2026-08-20)
  * No published mpg for the Power Pod kit. Closest published analog:
    NREL Coca-Cola Eaton parallel hybrid, Class 8 (NREL/TP-5400-53502):
      +13.7% in-service; +22% (CILCC) to +30.3% (WVU City) chassis dyno;
      highway-ish CARB HHDDT statistically no difference (~0-6%).
  * Chris's DFW day is P&D / shuttle, 180-280 mi = the city case (EST).
  * Diesel baseline EST 5.5-7 mpg on that day; 6.0 mpg used as default EST.

All fuel/economics inputs are scenario inputs. Defaults are the labeled
EST values above; diesel $/gal has NO default (price not in project files).
No electrical specs (V, A, kW, kWh) are used or claimed anywhere here.
US units: mi, gal, mpg, lb, ton, $.
"""
from __future__ import annotations

import argparse
import csv
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
DEFAULT_CSV_CANDIDATES = [
    os.path.join(HERE, "..", "DFW-CARRIER-SUBSET.csv"),
    "/workspace/christopher-olsen-projects/04-truck-electrification-network/DFW-CARRIER-SUBSET.csv",
]

NREL_SOURCE = "NREL Coca-Cola Eaton hybrid, NREL/TP-5400-53502 (analog, not a Power Pod measurement)"
BANDS = {
    "in_service": {"label": "In-service fleet (+13.7%)", "low": 0.137, "high": 0.137},
    "city":       {"label": "City cycle est (+22% to +30%)", "low": 0.22, "high": 0.30},
    "highway":    {"label": "Highway (~0% to 6%)", "low": 0.0, "high": 0.06},
}
LB_PER_TON = 2000.0


def _num(s):
    try:
        return float(str(s).replace(",", "").strip())
    except (TypeError, ValueError):
        return None


def find_csv(path=None):
    if path:
        if not os.path.isfile(path):
            raise FileNotFoundError(path)
        return path
    for c in DEFAULT_CSV_CANDIDATES:
        if os.path.isfile(c):
            return os.path.normpath(c)
    raise FileNotFoundError("DFW-CARRIER-SUBSET.csv not found; pass --csv")


def summarize_carriers(path=None):
    """Summarize the real CSV. TOTAL rows and GRAND SUBSET are kept separate
    from site rows so nothing is double counted. 'unpublished' stays None."""
    p = find_csv(path)
    with open(p, newline="", encoding="utf-8-sig") as f:
        rows = list(csv.DictReader(f))
    companies = {}
    order = []
    grand = None
    for r in rows:
        comp = (r.get("company") or "").strip()
        site = (r.get("site") or "").strip()
        if comp == "GRAND SUBSET":
            grand = r
            continue
        if comp not in companies:
            companies[comp] = {"company": comp, "sites": [], "total_row": None}
            order.append(comp)
        rec = {
            "site": site,
            "city": (r.get("city") or "").strip(),
            "doors_published": _num(r.get("doors_published")),
            "trailer_doors": _num(r.get("trailer_doors")),
            "trailers_est": _num(r.get("trailers_est")),
            "trucks_at_120mi": _num(r.get("trucks_at_120mi")),
            "trucks_at_250mi": _num(r.get("trucks_at_250mi")),
        }
        if site.upper() == "TOTAL":
            companies[comp]["total_row"] = rec
        else:
            companies[comp]["sites"].append(rec)
    out = []
    for c in order:
        e = companies[c]
        sites = e["sites"]
        pub = [s for s in sites if s["doors_published"] is not None]
        tr = e["total_row"] or {}
        out.append({
            "company": c,
            "site_count": len(sites),
            "sites_with_published_doors": len(pub),
            "doors_published_sum_sites": sum(s["doors_published"] for s in pub) if pub else None,
            "total_row_doors_published": tr.get("doors_published"),
            "total_row_trailer_doors": tr.get("trailer_doors"),
            "total_row_trailers_est": tr.get("trailers_est"),
            "sites": sites,
        })
    g = grand or {}
    return {
        "source_file": p,
        "row_count": len(rows),
        "company_count": len(out),
        "site_count": sum(e["site_count"] for e in out),
        "companies": out,
        "grand_subset": {
            "doors_published": _num(g.get("doors_published")),
            "trailer_doors": _num(g.get("trailer_doors")),
            "trailers_est": _num(g.get("trailers_est")),
            "trucks_at_120mi": _num(g.get("trucks_at_120mi")),
            "trucks_at_250mi": _num(g.get("trucks_at_250mi")),
        } if grand else None,
        "note": "Unpublished doors stay unpublished (null); they are not counted as zero sites.",
    }


def fuel_savings(daily_miles=230.0, working_days=250.0, baseline_mpg=6.0,
                 diesel_price_per_gal=None, band="city"):
    if daily_miles <= 0 or baseline_mpg <= 0 or working_days <= 0:
        raise ValueError("daily miles, mpg and working days must be > 0")
    if band not in BANDS and band != "all":
        raise ValueError("band must be one of %s or all" % sorted(BANDS))
    gal_day = daily_miles / baseline_mpg
    keys = list(BANDS) if band == "all" else [band]
    res = {}
    for k in keys:
        b = BANDS[k]
        entry = {"label": b["label"]}
        for side in ("low", "high"):
            imp = b[side]
            mpg_h = baseline_mpg * (1.0 + imp)
            gal_h = daily_miles / mpg_h
            saved = gal_day - gal_h
            d = {
                "improvement_pct": imp * 100.0,
                "hybrid_mpg_est": mpg_h,
                "diesel_gal_per_day": gal_h,
                "gal_saved_per_day": saved,
                "gal_saved_per_year": saved * working_days,
            }
            if diesel_price_per_gal is not None:
                d["usd_saved_per_day"] = saved * diesel_price_per_gal
                d["usd_saved_per_year"] = saved * working_days * diesel_price_per_gal
            entry[side] = d
        res[k] = entry
    return {
        "inputs": {"daily_miles": daily_miles, "working_days": working_days,
                   "baseline_mpg": baseline_mpg, "diesel_price_per_gal": diesel_price_per_gal,
                   "band": band},
        "baseline_gal_per_day": gal_day,
        "baseline_gal_per_year": gal_day * working_days,
        "dfw_pd_city_case": 180.0 <= daily_miles <= 280.0,
        "bands": res,
        "source": NREL_SOURCE,
        "label": "EST analog bands; no published Power Pod kit mpg exists",
    }


def cube_weight_tax(daily_fuel_savings_usd=None, payload_lost_lb=None,
                    revenue_per_ton_mile=None, daily_miles=230.0,
                    penalty_per_load_usd=None, loads_per_day=1.0,
                    cube_lost_pct=None, revenue_per_load_usd=None):
    """Compare daily fuel savings against the daily revenue lost to the
    cube/weight tax of carrying snap-in trip packs.

    Penalty model (only terms with user inputs are counted):
      weight: (payload_lost_lb / 2000) * revenue_per_ton_mile * daily_miles
      load:   penalty_per_load_usd * loads_per_day
      cube:   cube_lost_pct/100 * revenue_per_load_usd * loads_per_day
    Verdict:
      savings >= penalty -> trip packs pay their tax on this lane
      savings <  penalty -> dedicated energy trailer
    """
    terms = {}
    if payload_lost_lb is not None and revenue_per_ton_mile is not None:
        terms["weight_ton_mile_usd_per_day"] = payload_lost_lb / LB_PER_TON * revenue_per_ton_mile * daily_miles
    if penalty_per_load_usd is not None:
        terms["per_load_penalty_usd_per_day"] = penalty_per_load_usd * loads_per_day
    if cube_lost_pct is not None and revenue_per_load_usd is not None:
        terms["cube_usd_per_day"] = cube_lost_pct / 100.0 * revenue_per_load_usd * loads_per_day
    missing = []
    if daily_fuel_savings_usd is None:
        missing.append("daily fuel savings $ (needs diesel $/gal)")
    if not terms:
        missing.append("cube/weight tax inputs (payload lb lost + $/ton-mile, $/load penalty, or cube % lost + $/load)")
    if payload_lost_lb is not None and revenue_per_ton_mile is None and penalty_per_load_usd is None:
        missing.append("revenue per ton-mile for the payload-lb input")
    out = {
        "inputs": {
            "daily_fuel_savings_usd": daily_fuel_savings_usd,
            "payload_lost_lb": payload_lost_lb,
            "revenue_per_ton_mile": revenue_per_ton_mile,
            "daily_miles": daily_miles,
            "penalty_per_load_usd": penalty_per_load_usd,
            "loads_per_day": loads_per_day,
            "cube_lost_pct": cube_lost_pct,
            "revenue_per_load_usd": revenue_per_load_usd,
        },
        "penalty_terms_usd_per_day": terms,
        "scenario_input_label": "Scenario Input (unlocked) - user supplied; no pack weight/cube spec claimed",
    }
    if missing:
        out["penalty_usd_per_day"] = sum(terms.values()) if terms else None
        out["verdict_code"] = "insufficient_input"
        out["verdict"] = "Scenario input needed: " + "; ".join(missing)
        out["margin_usd_per_day"] = None
        return out
    pen = sum(terms.values())
    margin = daily_fuel_savings_usd - pen
    out["penalty_usd_per_day"] = pen
    out["margin_usd_per_day"] = margin
    if margin >= 0:
        out["verdict_code"] = "trip_packs"
        out["verdict"] = "Trip packs Soft-PASS on this lane (fuel savings cover the cube/weight tax)"
    else:
        out["verdict_code"] = "energy_trailer"
        out["verdict"] = "Use dedicated energy trailer (cube/weight tax exceeds fuel savings)"
    # break-even payload loss if ton-mile revenue known
    if revenue_per_ton_mile and daily_miles > 0:
        other = pen - terms.get("weight_ton_mile_usd_per_day", 0.0)
        be_usd = daily_fuel_savings_usd - other
        out["breakeven_payload_lost_lb"] = max(0.0, be_usd / (revenue_per_ton_mile * daily_miles) * LB_PER_TON)
    return out


def analyze(csv_path=None, daily_miles=230.0, working_days=250.0, baseline_mpg=6.0,
            diesel_price_per_gal=None, band="all", payload_lost_lb=None,
            revenue_per_ton_mile=None, penalty_per_load_usd=None, loads_per_day=1.0,
            cube_lost_pct=None, revenue_per_load_usd=None, tax_band=None):
    fuel = fuel_savings(daily_miles, working_days, baseline_mpg, diesel_price_per_gal, band)
    tb = tax_band or ("city" if 180.0 <= daily_miles <= 280.0 else "in_service")
    if tb not in BANDS:
        raise ValueError("tax band must be one of %s" % sorted(BANDS))
    taxes = {}
    for side in ("low", "high"):
        sav = fuel_savings(daily_miles, working_days, baseline_mpg, diesel_price_per_gal, tb)["bands"][tb][side]
        taxes[side] = cube_weight_tax(sav.get("usd_saved_per_day"), payload_lost_lb,
                                      revenue_per_ton_mile, daily_miles, penalty_per_load_usd,
                                      loads_per_day, cube_lost_pct, revenue_per_load_usd)
    try:
        carriers = summarize_carriers(csv_path)
    except FileNotFoundError as e:
        carriers = {"error": str(e)}
    return {"fuel": fuel, "tax_band_used": tb, "cube_weight_tax": taxes, "carriers": carriers}


def main(argv=None):
    ap = argparse.ArgumentParser(description="DFW P&D duty cycle + cube/weight tax analyzer")
    ap.add_argument("--csv", default=None, help="override path to DFW-CARRIER-SUBSET.csv")
    ap.add_argument("--daily-miles", type=float, default=230.0)
    ap.add_argument("--working-days", type=float, default=250.0)
    ap.add_argument("--baseline-mpg", type=float, default=6.0, help="EST diesel baseline (HYBRID-MPG.txt 5.5-7)")
    ap.add_argument("--diesel-price", type=float, default=None, help="Scenario input $/gal (no default)")
    ap.add_argument("--band", default="all", choices=sorted(BANDS) + ["all"])
    ap.add_argument("--tax-band", default=None, choices=sorted(BANDS))
    ap.add_argument("--payload-lost-lb", type=float, default=None)
    ap.add_argument("--revenue-per-ton-mile", type=float, default=None)
    ap.add_argument("--penalty-per-load", type=float, default=None)
    ap.add_argument("--loads-per-day", type=float, default=1.0)
    ap.add_argument("--cube-lost-pct", type=float, default=None)
    ap.add_argument("--revenue-per-load", type=float, default=None)
    ap.add_argument("--json", action="store_true")
    a = ap.parse_args(argv)
    res = analyze(a.csv, a.daily_miles, a.working_days, a.baseline_mpg, a.diesel_price, a.band,
                  a.payload_lost_lb, a.revenue_per_ton_mile, a.penalty_per_load, a.loads_per_day,
                  a.cube_lost_pct, a.revenue_per_load, a.tax_band)
    if a.json:
        json.dump(res, sys.stdout, indent=2)
        print()
        return 0
    f = res["fuel"]
    print("DFW P&D duty cycle: %.0f mi/day x %.0f days/yr, baseline %.2f mpg (EST), diesel $/gal: %s" % (
        a.daily_miles, a.working_days, a.baseline_mpg,
        "scenario input not given" if a.diesel_price is None else "%.3f" % a.diesel_price))
    print("Baseline diesel: %.2f gal/day, %.0f gal/yr" % (f["baseline_gal_per_day"], f["baseline_gal_per_year"]))
    print("Source: %s" % f["source"])
    for k, b in f["bands"].items():
        for side in ("low", "high"):
            d = b[side]
            usd = "" if "usd_saved_per_year" not in d else "  $%.0f/yr" % d["usd_saved_per_year"]
            print("  %-32s %+5.1f%%  %.2f mpg  saved %.2f gal/day  %.0f gal/yr%s" % (
                b["label"] if side == "low" else "", d["improvement_pct"], d["hybrid_mpg_est"],
                d["gal_saved_per_day"], d["gal_saved_per_year"], usd))
            if b["low"]["improvement_pct"] == b["high"]["improvement_pct"]:
                break
    print("Cube/weight tax (band: %s):" % res["tax_band_used"])
    for side, t in res["cube_weight_tax"].items():
        print("  %-4s %s" % (side, t["verdict"]))
        if t["low" if False else "margin_usd_per_day"] is not None:
            print("       savings margin $%.2f/day, penalty $%.2f/day" % (t["margin_usd_per_day"], t["penalty_usd_per_day"]))
    c = res["carriers"]
    if "error" in c:
        print("Carrier CSV: %s" % c["error"])
    else:
        print("DFW carrier subset (%s): %d companies, %d sites" % (c["source_file"], c["company_count"], c["site_count"]))
        print("  %-16s %5s %9s %12s %12s" % ("company", "sites", "pub.doors", "TOTAL doors", "TOTAL trl dr"))
        for e in c["companies"]:
            fmt = lambda x: "-" if x is None else "%.0f" % x
            print("  %-16s %5d %9s %12s %12s" % (e["company"], e["site_count"], fmt(e["doors_published_sum_sites"]),
                                               fmt(e["total_row_doors_published"]), fmt(e["total_row_trailer_doors"])))
        g = c["grand_subset"]
        if g:
            print("  GRAND SUBSET doors %s, trailer doors %s, trailers EST %s" % (
                g["doors_published"], g["trailer_doors"], g["trailers_est"]))
    return 0


if __name__ == "__main__":
    sys.exit(main())
