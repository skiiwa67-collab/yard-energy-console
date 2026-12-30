"""pytest suite for the Power Pod <-> Strip Electrical connection protocol sim."""
import copy
import hashlib
import json
import os
import re
import subprocess
import sys

import pytest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

import connection_protocol as cp  # noqa: E402
from plant_sim import bay62_state as strip  # noqa: E402

HTML = os.path.join(HERE, "power-pod-strip-connection-sim.html")
STRIP_SRC = "/workspace/strip-electrical-plant-sim/plant_sim/bay62_state.py"
STRIP_BAK = "/workspace/agent-backups/Strip-Electrical/plant-sim-2026-12-21/plant_sim/bay62_state.py"
FULL = ["LATCH_KINGPIN", "SEAT_HV_PLUG", "VERIFY_HVIL", "PRECHARGE", "ENABLE_TRACTION"]


def sha(p):
    with open(p, "rb") as f:
        return hashlib.sha256(f.read()).hexdigest()


def preset(pid):
    return [p for p in cp.canonical_presets() if p["id"] == pid][0]["bay62"]


# ------------------------------------------------------------ mirror fidelity
def test_mirror_is_byte_identical_to_strip_original():
    ours = sha(os.path.join(HERE, "plant_sim", "bay62_state.py"))
    assert sha(os.path.join(HERE, "bay62_state.py")) == ours
    src = STRIP_SRC if os.path.exists(STRIP_SRC) else STRIP_BAK
    assert ours == sha(src)


# ------------------------------------------------------------ Stage 1: 10 canonical cases
EXPECTED = {
    "healthy": ("CONDUCTING", "green", True),
    "left_only": ("IDLE", "dim", False),
    "right_only": ("IDLE", "dim", False),
    "both_open": ("IDLE", "dim", False),
    "on_seam": ("IDLE", "dim", False),
    "flooded_iced": ("IDLE", "dim", False),
    "worn": ("WORN", "amber", False),
    "fault": ("FAULT", "red", False),
    "fault_worn": ("FAULT", "red", False),
    "idle_skin_pv": ("IDLE", "dim", False),
}


def test_ten_canonical_presets_exist():
    assert [p["id"] for p in cp.canonical_presets()] == list(EXPECTED)


@pytest.mark.parametrize("pid", list(EXPECTED))
def test_canonical_bay62_case(pid):
    r = cp.evaluate({"preset": pid})
    t = r["stage1"]["target"]
    st, lamp, watts = EXPECTED[pid]
    assert (t["state"], t["lamp_color"], t["watts_may_flow"]) == (st, lamp, watts)
    assert t["contract"] == "bay-telemetry/v1"
    assert t["lamp_loop"] == "own non-HV loop"
    direct = strip.evaluate_bay(strip.BayInputs(**preset(pid)))
    for k in ("state", "lamp_color", "watts_may_flow", "reasons", "inputs"):
        assert t[k] == direct[k]
    if pid in ("left_only", "right_only"):
        assert any("cocked trailer" in x for x in t["reasons"])
    if pid == "on_seam":
        assert any("dead rubber" in x for x in t["reasons"])
    if pid == "flooded_iced":
        assert any("weather, not a lamp" in x for x in t["reasons"])
        assert r["stage2"]["strip_ext"]["weather_ice_flag"] is True
        assert t["lamp_color"] == "dim"


def test_priority_fault_over_worn_over_conducting_over_idle():
    assert cp.evaluate({"preset": "fault_worn"})["stage1"]["target"]["state"] == "FAULT"
    worn_idle_inputs = dict(preset("worn"), on_seam=True, left_foot_closed=False)
    assert cp.evaluate({"bay62": worn_idle_inputs})["stage1"]["target"]["state"] == "WORN"
    assert cp.evaluate({"preset": "healthy"})["stage1"]["target"]["state"] == "CONDUCTING"
    # wear_threshold None = SPEC pending: never WORN however high the counter
    assert cp.evaluate({"bay62": dict(preset("healthy"), wear_count=10**6, wear_threshold=None)})["stage1"]["target"]["state"] == "CONDUCTING"


def test_case10_skin_pv_feeds_modules_when_pad_idle_worn_or_fault():
    r = cp.evaluate({"preset": "idle_skin_pv"})
    assert r["stage1"]["target"]["state"] == "IDLE"
    assert r["stage2"]["skin_pv_to_modules_kw"] == 1.2
    assert r["flows"]["skin_pv_to_modules"] and not r["flows"]["dock_to_trailer"]
    for extra in ({"wear_count": 9, "wear_threshold": 9}, {"fault_latched": True}):
        b = dict(preset("idle_skin_pv"), **extra)
        rr = cp.evaluate({"bay62": b})
        assert rr["stage1"]["target"]["state"] in ("WORN", "FAULT")
        assert rr["stage2"]["skin_pv_to_modules_kw"] == 1.2
    # no trailer -> no skin PV to modules
    assert cp.evaluate({"bay62": dict(preset("idle_skin_pv"), trailer_present=False)})["stage2"]["skin_pv_to_modules_kw"] == 0.0


def test_strip_keys_exact():
    t = cp.evaluate({"preset": "healthy"})["stage1"]["target"]
    for k in ("contract", "bay_id", "state", "lamp_color", "watts_may_flow", "pad_watts_allowed", "bidirectional",
              "skin_pv_to_modules_kw", "lamp_loop", "reasons", "inputs"):
        assert k in t


# ------------------------------------------------------------ isolation
@pytest.mark.parametrize("pid,kind", [("fault", "FAULT"), ("worn", "WORN")])
def test_bay62_isolation_neighbors_and_run(pid, kind):
    r = cp.evaluate({"preset": pid})
    win = {b["bay_id"]: b for b in r["stage1"]["window"]}
    assert win[62]["state"] == kind
    assert win[61]["state"] == "CONDUCTING" and win[63]["state"] == "CONDUCTING"
    run = r["stage1"]["run"]
    assert run["isolated_bays"] == [62]
    assert len(run["conducting_bays"]) == 200 and run["run_alive"]
    iso = strip.isolation_check(62, (61, 63), kind)
    assert iso["pass"] and iso["full_run_conducting"] == len(run["conducting_bays"])


def test_blown_lateral_isolates_zone_not_201_doors():
    r = cp.evaluate({"preset": "healthy", "lateral_a_blown": True})
    run = r["stage1"]["run"]
    assert run["lateral_isolated_bays"] == list(range(1, 101))
    assert len(run["conducting_bays"]) == 101 and run["run_alive"]
    assert r["stage1"]["target"]["lateral_zone_ok"] is False
    assert r["stage1"]["target"]["effective_watts_may_flow"] is False
    # cassette lamp itself is unchanged by the lateral (lamp is per cassette)
    assert r["stage1"]["target"]["state"] == "CONDUCTING"
    assert r["stage2"]["strip_ext"]["equalize_dir"] == "none"
    rb = cp.evaluate({"preset": "healthy", "lateral_b_blown": True})["stage1"]["run"]
    assert rb["lateral_isolated_bays"] == list(range(101, 202)) and len(rb["conducting_bays"]) == 100


# ------------------------------------------------------------ Stage 2
def test_stage2_jumper_checks():
    ok = cp.evaluate({"preset": "healthy"})["stage2"]
    assert ok["strip_ext"]["equalize_dir"] == "to_trailer" and ok["steel_leg_bus"] is False
    wet = cp.evaluate({"preset": "healthy", "gland_moisture_ok": False})["stage2"]
    assert wet["strip_ext"]["equalize_dir"] == "none" and any("gland" in x for x in wet["reasons"])
    loop = cp.evaluate({"preset": "healthy", "crank_walk_loop_ok": False})["stage2"]
    assert loop["strip_ext"]["equalize_dir"] == "none"
    for tele in (14, 17, 19):
        assert cp.evaluate({"preset": "healthy", "telescope_in": tele})["stage2"]["strip_ext"]["telescope_in"] == tele
    with pytest.raises(ValueError):
        cp.evaluate({"preset": "healthy", "telescope_in": 16})
    back = cp.evaluate({"preset": "healthy", "equalize_request": "to_powerpack"})["stage2"]
    assert back["strip_ext"]["equalize_dir"] == "to_powerpack"
    isl = cp.evaluate({"preset": "healthy", "equalize_request": "to_powerpack", "yard_island_flag": True})
    assert isl["stage2"]["strip_ext"]["equalize_dir"] == "none"
    assert isl["stage2"]["strip_ext"]["yard_island_flag"] is True
    assert isl["stage1"]["target"]["lamp_color"] == "green"  # island is not a pad lamp
    iced = cp.evaluate({"preset": "flooded_iced"})
    assert iced["stage2"]["strip_ext"]["weather_ice_flag"] is True and iced["stage1"]["target"]["lamp_color"] == "dim"
    assert set(ok["strip_ext"]) == {"gland_moisture_ok", "telescope_in", "lateral_zone_ok", "equalize_dir",
                                    "weather_ice_flag", "yard_island_flag"}


# ------------------------------------------------------------ Stage 3 modes
def test_mode_dropped_trailer_dock():
    r = cp.evaluate({"preset": "healthy", "operating_mode": "DROPPED_TRAILER_DOCK", "sequence": FULL})
    assert r["flows"]["dock_to_trailer"]
    assert r["stage3"]["hitch_hop_state"] == "HVIL_CAPPED_OPEN"
    assert r["stage3"]["hvil_ok"] is False and r["stage3"]["axle2_enable"] is False
    assert not r["flows"]["hitch_hop_hv_linked"]


def test_mode_hitched_at_dock():
    r = cp.evaluate({"preset": "healthy", "operating_mode": "HITCHED_AT_DOCK", "sequence": FULL})
    assert r["stage3"]["hitch_hop_state"] == "TRACTION_READY" and r["stage3"]["hvil_ok"]
    assert r["flows"]["dock_to_trailer"] and r["flows"]["hitch_hop_hv_linked"]
    assert r["stage3"]["axle2_enable"] is False  # docked, not driving


def test_mode_road_regen_is_not_dock():
    seq = FULL
    r = cp.evaluate({"preset": "healthy", "operating_mode": "ROAD_PROPEL_REGEN", "sequence": seq, "regen_request": True})
    assert r["stage1"]["target"]["state"] == "IDLE"
    assert r["stage2"]["strip_ext"]["equalize_dir"] == "none"
    assert not r["flows"]["dock_to_trailer"]
    assert r["stage3"]["regen_active"] and r["flows"]["pods_regen_to_modules"]
    p = cp.evaluate({"preset": "healthy", "operating_mode": "ROAD_PROPEL_REGEN", "sequence": seq})
    assert p["stage3"]["propel_active"] and not p["stage3"]["regen_active"]
    for m in ("DROPPED_TRAILER_DOCK", "HITCHED_AT_DOCK"):
        d = cp.evaluate({"preset": "healthy", "operating_mode": m, "sequence": seq, "regen_request": True})
        assert d["stage3"]["regen_active"] is False
    bev = cp.evaluate({"preset": "healthy", "operating_mode": "ROAD_PROPEL_REGEN", "sequence": seq,
                       "regen_request": True, "fleet_class": "bev_semi_class"})
    assert bev["stage3"]["regen_active"] is False  # BEV Semi-class carries no pods


# ------------------------------------------------------------ HVIL sequencer
@pytest.mark.parametrize("gen", ["GEN1_MANUAL", "GEN2_AUTO_MATE"])
def test_sequence_happy_path(gen):
    q = cp.run_sequence(FULL, gen)
    assert [h["to"] for h in q["history"]] == cp.SEQ_ORDER[1:]
    assert q["state"] == "TRACTION_READY"


@pytest.mark.parametrize("gen", ["GEN1_MANUAL", "GEN2_AUTO_MATE"])
@pytest.mark.parametrize("state_prefix,energized", [(FULL[:4], True), (FULL, True)])
def test_break_before_make_open_hvil_while_energized(gen, state_prefix, energized):
    q = cp.run_sequence(state_prefix + ["OPEN_HVIL"], gen)
    assert q["state"] == "HVIL_OPEN_TRIP"
    for m in ("HITCHED_AT_DOCK", "ROAD_PROPEL_REGEN"):
        r = cp.evaluate({"operating_mode": m, "regen_request": True}, q)
        assert r["stage3"]["hvil_ok"] is False and r["stage3"]["axle2_enable"] is False
        assert r["stage3"]["regen_active"] is False and r["stage3"]["propel_active"] is False
    # latched until reset; reset allowed because de-energized after trip
    assert cp.run_sequence(state_prefix + ["OPEN_HVIL", "ENABLE_TRACTION"], gen)["state"] == "HVIL_OPEN_TRIP"
    assert cp.run_sequence(state_prefix + ["OPEN_HVIL", "RESET"], gen)["state"] == "UNCOUPLED_SAFE"


@pytest.mark.parametrize("bad", [
    ["SEAT_HV_PLUG"], ["VERIFY_HVIL"], ["PRECHARGE"], ["ENABLE_TRACTION"],
    ["LATCH_KINGPIN", "VERIFY_HVIL"], ["LATCH_KINGPIN", "SEAT_HV_PLUG", "PRECHARGE"],
    ["LATCH_KINGPIN", "SEAT_HV_PLUG", "VERIFY_HVIL", "ENABLE_TRACTION"],
    ["LATCH_KINGPIN", "ENABLE_TRACTION"],
])
@pytest.mark.parametrize("gen", ["GEN1_MANUAL", "GEN2_AUTO_MATE"])
def test_out_of_order_is_sequence_violation(bad, gen):
    q = cp.run_sequence(bad, gen)
    assert q["state"] == "SEQUENCE_VIOLATION"
    q2 = cp.run_sequence(bad + FULL, gen)
    assert q2["state"] == "SEQUENCE_VIOLATION"  # cannot energize until reset


@pytest.mark.parametrize("prefix", [FULL[:4], FULL])
def test_hot_unplug(prefix):
    assert cp.run_sequence(prefix + ["UNPLUG"])["state"] == "PLUG_REMOVED_HOT_FAULT"
    # unplug while de-energized is not a fault
    assert cp.run_sequence(FULL[:2] + ["UNPLUG"])["state"] == "KINGPIN_LATCHED"


def test_reset_refused_while_energized():
    assert cp.run_sequence(FULL + ["RESET"])["state"] == "TRACTION_READY"


def test_gen2_never_bypasses_hvil():
    q = cp.run_sequence(["LATCH_KINGPIN", "SEAT_HV_PLUG", "PRECHARGE"], "GEN2_AUTO_MATE")
    assert q["state"] == "SEQUENCE_VIOLATION"
    q = cp.run_sequence(["LATCH_KINGPIN", "SEAT_HV_PLUG"], "GEN2_AUTO_MATE")
    assert q["state"] == "HV_PLUG_SEATED"
    assert "HVIL still required" in q["history"][-1]["note"]
    r = cp.evaluate({"operating_mode": "ROAD_PROPEL_REGEN", "generation": "GEN2_AUTO_MATE"}, q)
    assert r["stage3"]["axle2_enable"] is False
    assert r["stage3"]["gen_badge"] == "FUTURE CONCEPT (NOT GEN 1)"
    # Gen 2 reaches ready only through the same HVIL step
    assert cp.run_sequence(FULL, "GEN2_AUTO_MATE")["state"] == "TRACTION_READY"
    assert cp.run_sequence(FULL + ["OPEN_HVIL"], "GEN2_AUTO_MATE")["state"] == "HVIL_OPEN_TRIP"


def test_open_hvil_trips_are_logged_in_audit_chain():
    ch = cp.demo_chain()
    trips = [f for f in ch if f["hitch_hop_state"] == "HVIL_OPEN_TRIP"]
    assert trips and all(f["hvil_ok"] is False and f["axle2_enable"] is False for f in trips)


# ------------------------------------------------------------ Stage 4 chain / schema / SOC
def test_demo_chain_verifies_and_soc_is_dash():
    ch = cp.demo_chain()
    v = cp.verify_chain(ch)
    assert v["ok"] and v["checked"] == len(ch) == 23
    assert all(f["soc_pct"] is None for f in ch)
    assert cp.format_soc(None) == "\u2014"
    assert ch[0]["prev_hash"] == "0" * 64
    for a, b in zip(ch, ch[1:]):
        assert b["prev_hash"] == a["frame_hash"]


def test_schema_file_matches_and_frames_validate():
    with open(cp.SCHEMA_PATH, encoding="utf-8") as f:
        disk = json.load(f)
    assert disk == cp.SCHEMA and disk["$schema"].endswith("draft-07/schema#")
    for fr in cp.demo_chain():
        assert cp.validate_frame(fr) == []


def test_tamper_detection():
    ch = cp.demo_chain()
    t = copy.deepcopy(ch); t[4]["strip_ext"]["equalize_dir"] = "to_powerpack"
    v = cp.verify_chain(t); assert not v["ok"] and v["bad_index"] == 4
    t = copy.deepcopy(ch); t[2]["soc_pct"] = 80.0
    assert not cp.verify_chain(t)["ok"]
    t = copy.deepcopy(ch); del t[6]
    assert not cp.verify_chain(t)["ok"]
    t = copy.deepcopy(ch); t[3], t[4] = t[4], t[3]
    assert not cp.verify_chain(t)["ok"]
    t = copy.deepcopy(ch); t[1]["lamp_color"] = "green"
    assert cp.validate_frame(t[1])  # lamp/state invariant


def test_regen_never_marked_at_dock_in_frames():
    for f in cp.demo_chain():
        if f["operating_mode"] != "ROAD_PROPEL_REGEN":
            assert f["regen_active"] is False


def test_canonical_hash_matches_workbench_format():
    wb = "/workspace/christopher-olsen-projects/04-truck-electrification-network/power-pod-workbench/telemetry_schema.py"
    if not os.path.exists(wb):
        pytest.skip("workbench not present")
    code = ("import sys, json; sys.path.insert(0, %r); import telemetry_schema as t; "
            "fr = json.load(sys.stdin); print(t.canonical_json(fr))" % os.path.dirname(wb))
    fr = cp.demo_chain()[7]
    out = subprocess.run([sys.executable, "-c", code], input=json.dumps(fr), capture_output=True, text=True, check=True)
    assert out.stdout.strip() == cp.canonical_json(fr)


# ------------------------------------------------------------ CLI
def test_cli_json():
    out = subprocess.run([sys.executable, os.path.join(HERE, "connection_protocol.py"), "--preset", "all", "--json"],
                         capture_output=True, text=True, check=True)
    data = json.loads(out.stdout)
    assert len(data) == 10 and all(d["frame_schema_errors"] == [] for d in data)


# ------------------------------------------------------------ guardrails
def test_no_index_html_anywhere_in_folder():
    for root, dirs, files in os.walk(HERE):
        assert "index.html" not in [f.lower() for f in files], root


def test_html_standalone_and_named():
    assert os.path.exists(HTML)
    s = open(HTML, encoding="utf-8").read()
    assert not re.search(r"\bsrc\s*=", s, re.I)
    assert not re.search(r"\bhref\s*=", s, re.I)
    assert "fetch(" not in s
    assert "crypto.subtle" not in s
    assert "power-pod-strip-connection-sim" in s
    for label in ("PUBLISHED ANALOG", "TEST STAND-IN / SPEC PARAM", "EST", "1100 A", "NOT the bus", "not a lamp",
                  "FUTURE CONCEPT (NOT GEN 1)"):
        assert label in s, label
    # schema embedded
    assert "bay-telemetry/v1" in s and "strip_ext" in s


def test_no_invented_specs_in_engine_source():
    s = open(os.path.join(HERE, "connection_protocol.py"), encoding="utf-8").read()
    assert not re.search(r"\b\d+(\.\d+)?\s*(VDC|VAC|AWG)\b", s)
    assert "1100" not in s
