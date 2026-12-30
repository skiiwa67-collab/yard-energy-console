#!/usr/bin/env python3
"""Power Pod <-> Strip Electrical connection protocol engine (Stages 1-4).

Stage 1  Dock pad -> shoe -> cassette.  Delegates every bay evaluation to the
         mirrored Strip Electrical bay62_state.py (plant_sim/), so the
         bay-telemetry/v1 lamps and interlocks are Strip's verified logic.
Stage 2  In-tube jumper & trailer junction (strip_ext).
Stage 3  Trailer modules <-> tractor / Power Pod: operating modes and the
         Gen 1 manual hitch-hop + HVIL sequencer (Gen 2 auto-mate preview).
Stage 4  Combined Yard Software frame: bay-telemetry/v1 + strip_ext + Power Pod
         audit fields, chained with the workbench canonical SHA-256 format.

No hardware number is invented here. Scenario values are labeled
TEST STAND-IN / SPEC PARAM. SOC stays null ("\u2014") : a simulation is not a BMS log.
"""
from __future__ import annotations

import argparse
import copy
import hashlib
import json
import math
import os
import sys
from typing import Dict, List, Optional

HERE = os.path.dirname(os.path.abspath(__file__))
if HERE not in sys.path:
    sys.path.insert(0, HERE)

from plant_sim import bay62_state as strip  # mirrored, byte-identical Strip logic
from plant_sim.bay62_state import BayInputs

CONTRACT = strip.CONTRACT_VERSION  # "bay-telemetry/v1"
GENESIS = "0" * 64
SCHEMA_PATH = os.path.join(HERE, "connection_telemetry_schema.json")

TARGET_BAY = 62
WINDOW_BAYS = [60, 61, 62, 63, 64, 65, 66]
NEIGHBORS = (61, 63)
RUN_DOORS_EST = 201               # EST door count
# TEST STAND-IN / SPEC PARAM: lateral spacing is SPEC pending (GEN1-PAD-SPEC "Not yet").
# The zone split below is a scenario layout for the sim, not a measured spacing.
LATERAL_ZONES_STAND_IN = {"A": list(range(1, 101)), "B": list(range(101, 202))}
TELESCOPE_PUBLISHED_IN = (14, 17, 19)   # PUBLISHED ANALOG: Jost travel 14 / 17 / 19 in

MODES = ("DROPPED_TRAILER_DOCK", "HITCHED_AT_DOCK", "ROAD_PROPEL_REGEN")
GENS = ("GEN1_MANUAL", "GEN2_AUTO_MATE")
FLEET_CLASSES = ("straight_diesel", "diesel_pod", "bev_semi_class")
EQUALIZE_DIRS = ("to_trailer", "to_powerpack", "none")

SEQ_ORDER = ["UNCOUPLED_SAFE", "KINGPIN_LATCHED", "HV_PLUG_SEATED", "HVIL_CONTINUITY_OK",
             "PRECHARGE_COMPLETE", "TRACTION_READY"]
SEQ_FAULTS = ["HVIL_OPEN_TRIP", "SEQUENCE_VIOLATION", "PLUG_REMOVED_HOT_FAULT"]
SEQ_STATES = SEQ_ORDER + SEQ_FAULTS
ACTIONS = ["LATCH_KINGPIN", "SEAT_HV_PLUG", "VERIFY_HVIL", "PRECHARGE", "ENABLE_TRACTION",
           "OPEN_HVIL", "UNPLUG", "RESET"]
# Discrete HVIL-loop state: the Gen 1 manual hitch hop is intentionally OPEN / CAPPED
# while the trailer is dropped (no tractor on the other end of the hop).
HVIL_CAPPED = "HVIL_CAPPED_OPEN"


def zone_of(bay_id: int) -> str:
    for z, ids in LATERAL_ZONES_STAND_IN.items():
        if bay_id in ids:
            return z
    raise ValueError("bay %r outside the 201-door EST run" % bay_id)


# =============================================================== Stage 1: pad
def bay_inputs_from(bay_id: int, d: Optional[Dict]) -> BayInputs:
    d = d or {}
    return BayInputs(
        bay_id=bay_id,
        left_foot_closed=bool(d.get("left_foot_closed", False)),
        right_foot_closed=bool(d.get("right_foot_closed", False)),
        on_seam=bool(d.get("on_seam", False)),
        flooded_or_iced=bool(d.get("flooded_or_iced", False)),
        wear_count=int(d.get("wear_count", 0)),
        wear_threshold=d.get("wear_threshold", None),
        fault_latched=bool(d.get("fault_latched", False)),
        skin_pv_kw=float(d.get("skin_pv_kw", 0.0)),
        trailer_present=bool(d.get("trailer_present", False)),
    )


def canonical_presets() -> List[Dict]:
    """The 10 canonical Bay-62 cases, built from Strip's own bay62_interlock_matrix inputs."""
    base = dict(bay_id=62, trailer_present=True, skin_pv_kw=0.0)
    cases = [
        ("healthy", "Healthy both-feet clear", dict(left_foot_closed=True, right_foot_closed=True)),
        ("left_only", "Left-foot only (cocked trailer)", dict(left_foot_closed=True, right_foot_closed=False)),
        ("right_only", "Right-foot only (cocked trailer)", dict(left_foot_closed=False, right_foot_closed=True)),
        ("both_open", "Both open", dict()),
        ("on_seam", "On-seam (dead rubber)", dict(left_foot_closed=True, right_foot_closed=True, on_seam=True)),
        ("flooded_iced", "Flooded/iced (weather, not a lamp)", dict(left_foot_closed=True, right_foot_closed=True, flooded_or_iced=True)),
        ("worn", "Worn (amber, snap cassette)", dict(left_foot_closed=True, right_foot_closed=True, wear_count=500, wear_threshold=500)),
        ("fault", "Fault-latched (red)", dict(left_foot_closed=True, right_foot_closed=True, fault_latched=True)),
        ("fault_worn", "Fault + worn (FAULT wins)", dict(fault_latched=True, wear_count=900, wear_threshold=500)),
        ("idle_skin_pv", "Pad IDLE with skin PV on trailer", dict(skin_pv_kw=1.2)),
    ]
    return [{"id": cid, "label": lab, "bay62": {**base, **kw}} for cid, lab, kw in cases]


def _healthy_bay(i: int) -> Dict:
    return {"left_foot_closed": True, "right_foot_closed": True, "trailer_present": True}


def stage1(scn: Dict) -> Dict:
    mode = scn["operating_mode"]
    on_road = mode == "ROAD_PROPEL_REGEN"
    b62 = dict(scn["bay62"])
    if on_road:
        # On the road the trailer is not on any pad: no gear on a cassette.
        b62.update(left_foot_closed=False, right_foot_closed=False, trailer_present=True)
    overrides = scn.get("apron_bays", {}) or {}
    window_in = []
    for i in WINDOW_BAYS:
        if i == TARGET_BAY:
            d = b62
        else:
            d = overrides.get(str(i), overrides.get(i, _healthy_bay(i)))
        window_in.append(bay_inputs_from(i, d))
    laterals = {"A": bool(scn.get("lateral_a_blown", False)), "B": bool(scn.get("lateral_b_blown", False))}
    window = []
    for bi in window_in:
        t = strip.evaluate_bay(bi)
        z = zone_of(bi.bay_id)
        zok = not laterals[z]
        t["lateral_zone"] = z
        t["lateral_zone_ok"] = zok
        t["effective_watts_may_flow"] = bool(t["watts_may_flow"] and zok)
        window.append(t)
    tgt = [t for t in window if t["bay_id"] == TARGET_BAY][0]

    # 201-door EST run rollup: every door loaded & healthy except Bay 62, which carries the
    # scenario inputs. A blown lateral isolates its protection zone only.
    run = []
    for i in range(1, RUN_DOORS_EST + 1):
        bi = bay_inputs_from(i, b62 if i == TARGET_BAY else _healthy_bay(i))
        t = strip.evaluate_bay(bi)
        z = zone_of(i)
        eff = bool(t["watts_may_flow"] and not laterals[z])
        run.append((i, t["state"], z, eff))
    cassette_isolated = [i for i, st, z, eff in run if st in ("WORN", "FAULT")]
    lateral_isolated = [i for i, st, z, eff in run if laterals[z]]
    isolated = sorted(set(cassette_isolated) | set(lateral_isolated))
    conducting = [i for i, st, z, eff in run if eff]
    return {
        "target": tgt,
        "window": window,
        "laterals_blown": laterals,
        "run": {
            "contract": CONTRACT,
            "doors_est": RUN_DOORS_EST,
            "doors_label": "EST",
            "conducting_bays": conducting,
            "isolated_bays": isolated,
            "cassette_isolated_bays": cassette_isolated,
            "lateral_isolated_bays": lateral_isolated,
            "run_alive": len(conducting) > 0,
            "lateral_zone_layout": "TEST STAND-IN / SPEC PARAM: zone A doors 1-100, zone B doors 101-201",
            "note": "one bay WORN/FAULT isolates that bay only; a blown lateral isolates its protection zone, not 201 doors",
        },
    }


# =============================================================== Stage 2: jumper
def stage2(scn: Dict, s1: Dict) -> Dict:
    mode = scn["operating_mode"]
    on_road = mode == "ROAD_PROPEL_REGEN"
    tgt = s1["target"]
    gland_ok = bool(scn.get("gland_moisture_ok", True))
    loop_ok = bool(scn.get("crank_walk_loop_ok", True))
    junction_ok = bool(scn.get("trailer_junction_ok", True))
    tele = scn.get("telescope_in", 17)
    if tele not in TELESCOPE_PUBLISHED_IN:
        raise ValueError("telescope_in must be one of 14, 17, 19 in (Jost PUBLISHED ANALOG)")
    island = bool(scn.get("yard_island_flag", False))
    weather_ice = bool(tgt["inputs"]["flooded_or_iced"])
    trailer_present = bool(tgt["inputs"]["trailer_present"])
    lateral_ok = bool(tgt["lateral_zone_ok"])
    reasons: List[str] = []
    jumper_ok = True
    if on_road:
        jumper_ok = False
        reasons.append("on road: gear up, shoe off the pad, jumper carries no dock energy")
    if not gland_ok:
        jumper_ok = False
        reasons.append("gland moisture: wet tube blocks flow between shoe and trailer junction")
    if not loop_ok:
        jumper_ok = False
        reasons.append("crank-walk service loop broken: jumper path open")
    if not junction_ok:
        jumper_ok = False
        reasons.append("trailer junction fault: modules path open")
    pad_path_ok = bool(tgt["watts_may_flow"]) and lateral_ok and jumper_ok and trailer_present
    if not tgt["watts_may_flow"]:
        reasons.append("pad bay %d is %s: no pad watts" % (TARGET_BAY, tgt["state"]))
    if not lateral_ok:
        reasons.append("lateral zone %s blown: its protection zone is isolated" % tgt["lateral_zone"])
    requested = scn.get("equalize_request", "to_trailer")
    if requested not in EQUALIZE_DIRS:
        raise ValueError("equalize_request must be to_trailer, to_powerpack or none")
    eq = "none"
    if pad_path_ok and requested != "none":
        if island and requested == "to_powerpack":
            reasons.append("yard island: external backfeed to powerpacks isolated (yard verb, not a pad lamp)")
        else:
            eq = requested
    elif pad_path_ok and requested == "none":
        reasons.append("equalize not requested")
    # Skin PV is on the trailer skin: it reaches the modules whenever the trailer is present and
    # its junction is healthy, whatever the pad lamp says (IDLE / WORN / FAULT) and on the road.
    skin = float(tgt["inputs"]["skin_pv_kw"]) if (trailer_present and junction_ok) else 0.0
    if jumper_ok and gland_ok and loop_ok and junction_ok and not reasons:
        reasons.append("jumper dry, loop intact, junction healthy")
    return {
        "strip_ext": {
            "gland_moisture_ok": gland_ok,
            "telescope_in": tele,
            "lateral_zone_ok": lateral_ok,
            "equalize_dir": eq,
            "weather_ice_flag": weather_ice,
            "yard_island_flag": island,
        },
        "crank_walk_loop_ok": loop_ok,
        "trailer_junction_ok": junction_ok,
        "steel_leg_bus": False,
        "steel_leg_note": "steel landing-gear leg is NOT the bus; jumper runs inside the tubes",
        "telescope_label": "PUBLISHED ANALOG (Jost travel 14 / 17 / 19 in)",
        "jumper_path_ok": jumper_ok,
        "pad_path_ok": pad_path_ok,
        "dock_charge_to_modules": eq == "to_trailer",
        "backfeed_to_powerpack": eq == "to_powerpack",
        "skin_pv_to_modules_kw": skin,
        "reasons": reasons,
    }


# =============================================================== Stage 3: HVIL sequencer
def new_sequencer(gen: str = "GEN1_MANUAL") -> Dict:
    return {"state": "UNCOUPLED_SAFE", "gen": gen, "history": []}


def _energized(state: str) -> bool:
    return state in ("PRECHARGE_COMPLETE", "TRACTION_READY")


def seq_step(seq: Dict, action: str) -> Dict:
    """One ordered transition of the Gen 1 manual hitch-hop + HVIL sequencer.
    Break-before-make: opening HVIL in any energized state opens contactors at once."""
    if action not in ACTIONS:
        raise ValueError("unknown action %r" % action)
    s = seq["state"]
    gen2 = seq["gen"] == "GEN2_AUTO_MATE"
    ev = {"action": action, "from": s}
    if action == "RESET":
        if _energized(s):
            ev["note"] = "reset refused while energized: open HVIL (break) first"
        else:
            seq["state"] = "UNCOUPLED_SAFE"
    elif action == "OPEN_HVIL":
        if _energized(s):
            seq["state"] = "HVIL_OPEN_TRIP"
            ev["note"] = "break-before-make: HVIL opened while energized; contactors opened, 0 torque/regen"
        elif s in SEQ_FAULTS:
            ev["note"] = "already tripped; reset to clear"
        elif s in ("HVIL_CONTINUITY_OK",):
            seq["state"] = "HV_PLUG_SEATED"
            ev["note"] = "HVIL opened before energizing; back to plug seated"
        else:
            ev["note"] = "HVIL already open; no change"
    elif action == "UNPLUG":
        if _energized(s):
            seq["state"] = "PLUG_REMOVED_HOT_FAULT"
            ev["note"] = "plug removed while energized: hot-unplug fault, contactors opened"
        elif s in SEQ_FAULTS:
            ev["note"] = "already tripped; reset to clear"
        elif s in ("HV_PLUG_SEATED", "HVIL_CONTINUITY_OK"):
            seq["state"] = "KINGPIN_LATCHED"
            ev["note"] = "plug removed while de-energized"
        else:
            ev["note"] = "no plug seated; no change"
    elif s in SEQ_FAULTS:
        seq["state"] = "SEQUENCE_VIOLATION" if s == "SEQUENCE_VIOLATION" else s
        ev["note"] = "fault latched (%s): reset required" % s
    else:
        idx = SEQ_ORDER.index(s)
        want = {"LATCH_KINGPIN": 0, "SEAT_HV_PLUG": 1, "VERIFY_HVIL": 2, "PRECHARGE": 3, "ENABLE_TRACTION": 4}[action]
        if idx == want:
            seq["state"] = SEQ_ORDER[want + 1]
            if action == "SEAT_HV_PLUG" and gen2:
                ev["note"] = "Gen 2 auto-mate coupler seated the HV contacts (FUTURE CONCEPT); HVIL still required next"
            else:
                ev["note"] = "advanced"
        elif idx > want:
            ev["note"] = "already done; no change"
        else:
            seq["state"] = "SEQUENCE_VIOLATION"
            ev["note"] = "out of order: %s attempted from %s (expected %s); energization blocked" % (
                action, s, ["LATCH_KINGPIN", "SEAT_HV_PLUG", "VERIFY_HVIL", "PRECHARGE", "ENABLE_TRACTION"][idx])
    ev["to"] = seq["state"]
    seq["history"].append(ev)
    return ev


def run_sequence(actions: List[str], gen: str = "GEN1_MANUAL") -> Dict:
    seq = new_sequencer(gen)
    for a in actions:
        seq_step(seq, a)
    return seq


def hvil_view(mode: str, seq: Dict) -> Dict:
    s = seq["state"]
    if mode == "DROPPED_TRAILER_DOCK":
        return {"hitch_hop_state": HVIL_CAPPED, "hvil_ok": False, "tractor_coupled": False,
                "axle2_enable": False, "sequencer_state": s,
                "note": "Gen 1 money case: dropped trailer charges on the strip; hitch hop intentionally open/capped"}
    ready = s == "TRACTION_READY"
    return {"hitch_hop_state": s, "hvil_ok": ready, "tractor_coupled": s != "UNCOUPLED_SAFE",
            "axle2_enable": bool(ready and mode == "ROAD_PROPEL_REGEN"), "sequencer_state": s,
            "note": "HVIL loop closed end-to-end only in TRACTION_READY" if not ready else "HVIL continuity OK, traction path enabled"}


# =============================================================== combined evaluation
DEFAULT_SCENARIO = {
    "preset": "healthy",
    "operating_mode": "DROPPED_TRAILER_DOCK",
    "generation": "GEN1_MANUAL",
    "fleet_class": "diesel_pod",
    "bay62": None,
    "apron_bays": {},
    "lateral_a_blown": False,
    "lateral_b_blown": False,
    "gland_moisture_ok": True,
    "crank_walk_loop_ok": True,
    "trailer_junction_ok": True,
    "telescope_in": 17,
    "yard_island_flag": False,
    "equalize_request": "to_trailer",
    "regen_request": False,
    "sequence": [],
}


def normalize(scn: Optional[Dict]) -> Dict:
    s = copy.deepcopy(DEFAULT_SCENARIO)
    s.update(scn or {})
    if s["operating_mode"] not in MODES:
        raise ValueError("operating_mode must be one of %s" % (MODES,))
    if s["generation"] not in GENS:
        raise ValueError("generation must be one of %s" % (GENS,))
    if s["fleet_class"] not in FLEET_CLASSES:
        raise ValueError("fleet_class must be one of %s" % (FLEET_CLASSES,))
    if s["bay62"] is None:
        pid = s.get("preset") or "healthy"
        m = [p for p in canonical_presets() if p["id"] == pid]
        if not m:
            raise ValueError("unknown preset %r" % pid)
        s["bay62"] = m[0]["bay62"]
    return s


def evaluate(scn: Optional[Dict] = None, seq: Optional[Dict] = None) -> Dict:
    s = normalize(scn)
    mode = s["operating_mode"]
    if seq is None:
        seq = run_sequence(list(s.get("sequence") or []), s["generation"])
    s1 = stage1(s)
    s2 = stage2(s, s1)
    hv = hvil_view(mode, seq)
    pod_present = s["fleet_class"] == "diesel_pod"
    regen = bool(mode == "ROAD_PROPEL_REGEN" and s.get("regen_request") and hv["axle2_enable"] and pod_present)
    propel = bool(mode == "ROAD_PROPEL_REGEN" and hv["axle2_enable"] and pod_present and not s.get("regen_request"))
    flows = {
        "dock_to_trailer": bool(s2["dock_charge_to_modules"]),
        "trailer_to_powerpack": bool(s2["backfeed_to_powerpack"]),
        "skin_pv_to_modules": s2["skin_pv_to_modules_kw"] > 0,
        "modules_to_pods_propel": propel,
        "pods_regen_to_modules": regen,
        "hitch_hop_hv_linked": bool(hv["hvil_ok"] and mode != "DROPPED_TRAILER_DOCK"),
    }
    verdict = []
    verdict += ["Stage 1 bay %d: %s (%s) - %s" % (TARGET_BAY, s1["target"]["state"], s1["target"]["lamp_color"], r)
                for r in s1["target"]["reasons"]]
    verdict += ["Stage 2: " + r for r in s2["reasons"]]
    if mode == "DROPPED_TRAILER_DOCK":
        verdict.append("Stage 3: dropped trailer - dock equalize + skin PV charge the trailer modules; hitch hop capped open")
    elif mode == "HITCHED_AT_DOCK":
        verdict.append("Stage 3: hitched at dock - hitch hop %s; dock energy still comes through the pad/jumper" % hv["hitch_hop_state"])
    else:
        verdict.append("Stage 3: road - pad disconnected; %s" % (
            "regen into trailer modules (road regen, NOT dock charge)" if regen else
            "pods propel from trailer modules" if propel else
            "axle-2 pods disabled (%s)" % ("no Power Pods on this fleet class" if not pod_present else "HVIL not TRACTION_READY")))
    if seq["history"]:
        last = seq["history"][-1]
        verdict.append("Sequencer: %s %s -> %s (%s)" % (last["action"], last["from"], last["to"], last.get("note", "")))
    return {
        "scenario": s,
        "stage1": s1,
        "stage2": s2,
        "stage3": {"operating_mode": mode, "generation": s["generation"],
                   "gen_badge": "GEN 1 MANUAL HITCH HOP" if s["generation"] == "GEN1_MANUAL" else "FUTURE CONCEPT (NOT GEN 1)",
                   **hv, "regen_active": regen, "propel_active": propel,
                   "regen_note": "Road regen is NOT dock charge: regen only flows on ROAD_PROPEL_REGEN with HVIL TRACTION_READY",
                   "history": seq["history"]},
        "flows": flows,
        "verdict": verdict,
    }


# =============================================================== Stage 4: frames + hash chain
def build_frame(result: Dict, event_id: str, timestamp_utc: str, unit_id: str = "SIM-TRAILER-62") -> Dict:
    s1t = result["stage1"]["target"]
    run = result["stage1"]["run"]
    s3 = result["stage3"]
    fr = {k: copy.deepcopy(s1t[k]) for k in ("contract", "bay_id", "state", "lamp_color", "watts_may_flow",
                                              "pad_watts_allowed", "bidirectional", "skin_pv_to_modules_kw",
                                              "lamp_loop", "reasons", "inputs")}
    # Combined skin PV uses the Stage 2 junction check (Strip's own value ignores junction health).
    fr["skin_pv_to_modules_kw"] = result["stage2"]["skin_pv_to_modules_kw"]
    fr["run"] = {"conducting_bays": list(run["conducting_bays"]), "isolated_bays": list(run["isolated_bays"]),
                 "run_alive": run["run_alive"]}
    fr["strip_ext"] = copy.deepcopy(result["stage2"]["strip_ext"])
    fr.update({
        "event_id": event_id,
        "timestamp_utc": timestamp_utc,
        "unit_id": unit_id,
        "fleet_class": result["scenario"]["fleet_class"],
        "hvil_ok": s3["hvil_ok"],
        "hitch_hop_state": s3["hitch_hop_state"],
        "operating_mode": s3["operating_mode"],
        "generation": s3["generation"],
        "regen_active": s3["regen_active"],
        "axle2_enable": s3["axle2_enable"],
        "soc_pct": None,
        "source": "SIM power-pod-strip-connection-sim - not a vehicle or yard log",
    })
    return fr


def _canon(o):
    """Same cross-language canonical text as power-pod-workbench/telemetry_schema.py."""
    if o is None:
        return "null"
    if isinstance(o, bool):
        return "true" if o else "false"
    if isinstance(o, int):
        return "%d.000000" % o
    if isinstance(o, float):
        if not math.isfinite(o):
            raise ValueError("non-finite number in frame")
        t = "%.6f" % o
        return "0.000000" if t == "-0.000000" else t
    if isinstance(o, str):
        return json.dumps(o, ensure_ascii=False)
    if isinstance(o, list):
        return "[" + ",".join(_canon(v) for v in o) + "]"
    if isinstance(o, dict):
        return "{" + ",".join(json.dumps(k, ensure_ascii=False) + ":" + _canon(o[k]) for k in sorted(o)) + "}"
    raise TypeError("unsupported type %r" % type(o))


def canonical_json(obj):
    return _canon(obj)


def compute_frame_hash(frame):
    body = {k: v for k, v in frame.items() if k != "frame_hash"}
    return hashlib.sha256(canonical_json(body).encode("utf-8")).hexdigest()


def build_chain(frames, genesis=GENESIS):
    out, prev = [], genesis
    for fr in frames:
        f = copy.deepcopy(fr)
        f.pop("frame_hash", None)
        f["prev_hash"] = prev
        f["frame_hash"] = compute_frame_hash(f)
        prev = f["frame_hash"]
        out.append(f)
    return out


def verify_chain(frames, genesis=GENESIS):
    prev = genesis
    for i, f in enumerate(frames):
        errs = validate_frame(f)
        if errs:
            return {"ok": False, "checked": i, "bad_index": i, "reason": "schema: " + "; ".join(errs)}
        if f.get("prev_hash") != prev:
            return {"ok": False, "checked": i, "bad_index": i, "reason": "prev_hash mismatch (frame removed, inserted or reordered)"}
        if compute_frame_hash(f) != f.get("frame_hash"):
            return {"ok": False, "checked": i, "bad_index": i, "reason": "frame_hash mismatch (frame content altered)"}
        prev = f["frame_hash"]
    return {"ok": True, "checked": len(frames), "bad_index": None, "reason": None, "head_hash": prev}


def format_soc(soc):
    return "\u2014" if soc is None else "%.1f%%" % float(soc)


def _ts(i: int) -> str:
    return "2026-12-22T13:%02d:%02d.000Z" % ((i // 60) % 60, i % 60)


def demo_chain() -> List[Dict]:
    """Deterministic audit chain: 10 canonical presets, then modes, lateral trips and HVIL events."""
    raw = []
    base = {"operating_mode": "DROPPED_TRAILER_DOCK"}
    for p in canonical_presets():
        raw.append(build_frame(evaluate({**base, "preset": p["id"]}), "preset-" + p["id"], _ts(len(raw))))
    seq = new_sequencer("GEN1_MANUAL")
    steps = [
        ({"operating_mode": "HITCHED_AT_DOCK"}, "LATCH_KINGPIN"),
        ({"operating_mode": "HITCHED_AT_DOCK"}, "SEAT_HV_PLUG"),
        ({"operating_mode": "HITCHED_AT_DOCK"}, "VERIFY_HVIL"),
        ({"operating_mode": "HITCHED_AT_DOCK"}, "PRECHARGE"),
        ({"operating_mode": "HITCHED_AT_DOCK"}, "ENABLE_TRACTION"),
        ({"operating_mode": "ROAD_PROPEL_REGEN"}, None),
        ({"operating_mode": "ROAD_PROPEL_REGEN", "regen_request": True}, None),
        ({"operating_mode": "ROAD_PROPEL_REGEN", "regen_request": True}, "OPEN_HVIL"),
        ({"operating_mode": "ROAD_PROPEL_REGEN"}, "RESET"),
        ({"operating_mode": "HITCHED_AT_DOCK"}, "SEAT_HV_PLUG"),
        ({"operating_mode": "DROPPED_TRAILER_DOCK", "lateral_a_blown": True}, "RESET"),
        ({"operating_mode": "DROPPED_TRAILER_DOCK", "yard_island_flag": True, "equalize_request": "to_powerpack"}, None),
        ({"operating_mode": "DROPPED_TRAILER_DOCK", "gland_moisture_ok": False}, None),
    ]
    for scn, act in steps:
        if act:
            seq_step(seq, act)
        raw.append(build_frame(evaluate(scn, seq), "step-%02d" % len(raw), _ts(len(raw))))
    return build_chain(raw)


# =============================================================== schema (draft-07)
def _bay_props():
    return {
        "bay_id": {"type": "integer"},
        "left_foot_closed": {"type": "boolean"},
        "right_foot_closed": {"type": "boolean"},
        "on_seam": {"type": "boolean"},
        "flooded_or_iced": {"type": "boolean"},
        "wear_count": {"type": "integer"},
        "wear_threshold": {"type": ["integer", "null"]},
        "fault_latched": {"type": "boolean"},
        "skin_pv_kw": {"type": "number", "minimum": 0, "description": "TEST STAND-IN / SPEC PARAM scenario input"},
        "trailer_present": {"type": "boolean"},
    }


SCHEMA = {
    "$schema": "http://json-schema.org/draft-07/schema#",
    "$id": "https://truck-electrification-network.local/power-pod/connection_telemetry_schema.json",
    "title": "Power Pod <-> Strip Electrical combined Yard Software frame",
    "description": "bay-telemetry/v1 (Strip Electrical) + strip_ext + Power Pod HVIL/mode audit fields, SHA-256 hash chained. soc_pct null = dash until logged.",
    "type": "object",
    "additionalProperties": False,
    "required": ["contract", "bay_id", "state", "lamp_color", "watts_may_flow", "pad_watts_allowed",
                 "bidirectional", "skin_pv_to_modules_kw", "lamp_loop", "reasons", "inputs", "run", "strip_ext",
                 "event_id", "timestamp_utc", "unit_id", "fleet_class", "hvil_ok", "hitch_hop_state",
                 "operating_mode", "generation", "regen_active", "axle2_enable", "soc_pct", "prev_hash", "frame_hash"],
    "properties": {
        "contract": {"type": "string", "enum": ["bay-telemetry/v1"]},
        "bay_id": {"type": "integer", "minimum": 1},
        "state": {"type": "string", "enum": ["CONDUCTING", "IDLE", "WORN", "FAULT"]},
        "lamp_color": {"type": "string", "enum": ["green", "dim", "amber", "red"]},
        "watts_may_flow": {"type": "boolean"},
        "pad_watts_allowed": {"type": "boolean"},
        "bidirectional": {"type": "boolean"},
        "skin_pv_to_modules_kw": {"type": "number", "minimum": 0},
        "lamp_loop": {"type": "string", "enum": ["own non-HV loop"]},
        "reasons": {"type": "array", "items": {"type": "string"}},
        "inputs": {"type": "object", "additionalProperties": False, "required": list(_bay_props().keys()),
                   "properties": _bay_props()},
        "run": {"type": "object", "additionalProperties": False,
                "required": ["conducting_bays", "isolated_bays", "run_alive"],
                "properties": {"conducting_bays": {"type": "array", "items": {"type": "integer"}},
                               "isolated_bays": {"type": "array", "items": {"type": "integer"}},
                               "run_alive": {"type": "boolean"}}},
        "strip_ext": {"type": "object", "additionalProperties": False,
                      "required": ["gland_moisture_ok", "telescope_in", "lateral_zone_ok", "equalize_dir",
                                   "weather_ice_flag", "yard_island_flag"],
                      "properties": {"gland_moisture_ok": {"type": "boolean"},
                                     "telescope_in": {"type": "integer", "enum": [14, 17, 19],
                                                      "description": "PUBLISHED ANALOG Jost travel"},
                                     "lateral_zone_ok": {"type": "boolean"},
                                     "equalize_dir": {"type": "string", "enum": ["to_trailer", "to_powerpack", "none"]},
                                     "weather_ice_flag": {"type": "boolean", "description": "weather, not a lamp"},
                                     "yard_island_flag": {"type": "boolean", "description": "yard verb, not a pad lamp"}}},
        "event_id": {"type": "string", "minLength": 1},
        "timestamp_utc": {"type": "string", "pattern": "^\\d{4}-\\d{2}-\\d{2}T\\d{2}:\\d{2}:\\d{2}(\\.\\d{1,6})?Z$"},
        "unit_id": {"type": "string", "minLength": 1},
        "fleet_class": {"type": "string", "enum": list(FLEET_CLASSES)},
        "hvil_ok": {"type": "boolean"},
        "hitch_hop_state": {"type": "string", "enum": SEQ_STATES + [HVIL_CAPPED]},
        "operating_mode": {"type": "string", "enum": list(MODES)},
        "generation": {"type": "string", "enum": list(GENS)},
        "regen_active": {"type": "boolean", "description": "road regen into trailer modules; never dock charge"},
        "axle2_enable": {"type": "boolean"},
        "soc_pct": {"type": ["number", "null"], "minimum": 0, "maximum": 100,
                    "description": "null until a real BMS/module log frame arrives; display as \u2014"},
        "prev_hash": {"type": "string", "pattern": "^[0-9a-f]{64}$"},
        "frame_hash": {"type": "string", "pattern": "^[0-9a-f]{64}$"},
        "source": {"type": "string"},
    },
}


def _is_num(x):
    return isinstance(x, (int, float)) and not isinstance(x, bool) and math.isfinite(x)


def _type_ok(x, t):
    return {"null": x is None, "number": _is_num(x), "integer": isinstance(x, int) and not isinstance(x, bool),
            "string": isinstance(x, str), "boolean": isinstance(x, bool), "object": isinstance(x, dict),
            "array": isinstance(x, list)}.get(t, False)


def _check(v, p, path, errs):
    import re
    types = p["type"] if isinstance(p["type"], list) else [p["type"]]
    if not any(_type_ok(v, t) for t in types):
        errs.append("%s: wrong type (expected %s)" % (path, "/".join(types)))
        return
    if v is None:
        return
    if "enum" in p and v not in p["enum"]:
        errs.append("%s: %r not in enum" % (path, v))
    if "minimum" in p and _is_num(v) and v < p["minimum"]:
        errs.append("%s: below minimum" % path)
    if "maximum" in p and _is_num(v) and v > p["maximum"]:
        errs.append("%s: above maximum" % path)
    if "minLength" in p and isinstance(v, str) and len(v) < p["minLength"]:
        errs.append("%s: too short" % path)
    if "pattern" in p and isinstance(v, str) and not re.match(p["pattern"], v):
        errs.append("%s: does not match pattern" % path)
    if isinstance(v, dict) and ("properties" in p):
        props = p["properties"]
        for k in p.get("required", []):
            if k not in v:
                errs.append("%s: missing required field %s" % (path, k))
        if p.get("additionalProperties") is False:
            for k in v:
                if k not in props:
                    errs.append("%s: unexpected field %s" % (path, k))
        for k, x in v.items():
            if k in props:
                _check(x, props[k], path + "." + k, errs)
    if isinstance(v, list) and "items" in p:
        for i, x in enumerate(v):
            _check(x, p["items"], "%s[%d]" % (path, i), errs)


def validate_frame(frame, schema=None):
    errs: List[str] = []
    _check(frame, schema or SCHEMA, "frame", errs)
    if isinstance(frame, dict):
        # Cross-field invariants of the Strip lamp contract.
        lamp = {"CONDUCTING": "green", "IDLE": "dim", "WORN": "amber", "FAULT": "red"}
        if frame.get("state") in lamp and frame.get("lamp_color") != lamp[frame["state"]]:
            errs.append("frame: lamp_color does not match state")
        if frame.get("state") in lamp and frame.get("watts_may_flow") != (frame["state"] == "CONDUCTING"):
            errs.append("frame: watts_may_flow does not match state")
        if frame.get("regen_active") and frame.get("operating_mode") != "ROAD_PROPEL_REGEN":
            errs.append("frame: regen_active outside ROAD_PROPEL_REGEN (regen is not dock charge)")
    return errs


def write_schema(path=SCHEMA_PATH):
    with open(path, "w", encoding="utf-8") as f:
        json.dump(SCHEMA, f, indent=2, ensure_ascii=False)
        f.write("\n")
    return path


def to_jsonl(frames):
    return "\n".join(json.dumps(f, ensure_ascii=False) for f in frames) + "\n"


def main(argv=None):
    ap = argparse.ArgumentParser(description="Power Pod <-> Strip connection protocol engine")
    ap.add_argument("--preset", default="healthy", help="canonical preset id or 'all'")
    ap.add_argument("--mode", default="DROPPED_TRAILER_DOCK", choices=MODES)
    ap.add_argument("--gen", default="GEN1_MANUAL", choices=GENS)
    ap.add_argument("--sequence", default="", help="comma list of sequencer actions")
    ap.add_argument("--lateral-a-blown", action="store_true")
    ap.add_argument("--lateral-b-blown", action="store_true")
    ap.add_argument("--wet-gland", action="store_true")
    ap.add_argument("--island", action="store_true")
    ap.add_argument("--equalize", default="to_trailer", choices=EQUALIZE_DIRS)
    ap.add_argument("--regen", action="store_true")
    ap.add_argument("--json", action="store_true", help="print full evaluation JSON")
    ap.add_argument("--chain", action="store_true", help="print the demo audit chain as JSON")
    ap.add_argument("--write-schema", action="store_true")
    a = ap.parse_args(argv)
    if a.write_schema:
        print(write_schema())
        return 0
    if a.chain:
        ch = demo_chain()
        print(json.dumps({"frames": ch, "verify": verify_chain(ch)}, indent=2, ensure_ascii=False))
        return 0
    presets = [p["id"] for p in canonical_presets()] if a.preset == "all" else [a.preset]
    out = []
    for pid in presets:
        scn = {"preset": pid, "operating_mode": a.mode, "generation": a.gen,
               "sequence": [x for x in a.sequence.split(",") if x],
               "lateral_a_blown": a.lateral_a_blown, "lateral_b_blown": a.lateral_b_blown,
               "gland_moisture_ok": not a.wet_gland, "yard_island_flag": a.island,
               "equalize_request": a.equalize, "regen_request": a.regen}
        r = evaluate(scn)
        fr = build_chain([build_frame(r, "cli-" + pid, _ts(0))])[0]
        out.append({"preset": pid, "evaluation": r, "frame": fr, "frame_schema_errors": validate_frame(fr)})
    if a.json:
        print(json.dumps(out if len(out) > 1 else out[0], indent=2, ensure_ascii=False))
    else:
        for o in out:
            t = o["evaluation"]["stage1"]["target"]
            print("%-14s bay62=%-10s lamp=%-5s equalize=%-12s hvil=%-16s soc=%s" % (
                o["preset"], t["state"], t["lamp_color"], o["frame"]["strip_ext"]["equalize_dir"],
                o["frame"]["hitch_hop_state"], format_soc(o["frame"]["soc_pct"])))
    return 0


if __name__ == "__main__":
    sys.exit(main())
