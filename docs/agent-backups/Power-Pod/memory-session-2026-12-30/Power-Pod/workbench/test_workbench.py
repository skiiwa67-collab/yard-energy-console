"""pytest suite for the Power Pod engineering workbench."""
import copy
import json
import math
import os
import shutil
import subprocess

import pytest

import power_pod_sim as sim
import dfw_duty_cycle as dfw
import telemetry_schema as tel

HERE = os.path.dirname(os.path.abspath(__file__))


# ------------------------------------------------------------ tire curve
@pytest.mark.parametrize("name,peak", [("dry", 0.85), ("wet", 0.55), ("snow", 0.28), ("ice", 0.12)])
def test_tire_curve_peak_and_bounds(name, peak):
    s = sim.surface(name)
    assert s["mu_peak"] == peak
    assert sim.mu_long(0.0, s) == pytest.approx(0.0, abs=1e-12)
    sp = s["slip_peak"]
    mu_at_peak = sim.mu_long(sp, s)
    assert mu_at_peak == pytest.approx(peak, rel=1e-6)
    # peak is a maximum: neighbours and lock-up are lower
    for d in (0.03, 0.06):
        assert sim.mu_long(sp - d, s) < mu_at_peak
        assert sim.mu_long(sp + d, s) < mu_at_peak
    assert sim.mu_slide(s) < mu_at_peak
    for k in range(0, 101):
        x = k / 100
        m = sim.mu_long(x, s)
        assert 0.0 <= m <= peak + 1e-9
        assert sim.mu_long(-x, s) == pytest.approx(-m)


def test_surface_grip_ordering():
    peaks = [sim.surface(n)["mu_peak"] for n in ("dry", "wet", "snow", "ice")]
    assert peaks == sorted(peaks, reverse=True)
    assert sim.surface("black_ice")["key"] == "ice"
    with pytest.raises(ValueError):
        sim.surface("gravel")


# ------------------------------------------------------------ loads
def test_static_loads_and_axle2_split():
    ld = sim.static_loads("loaded")
    assert ld["combo_lb"] == pytest.approx(80000)
    assert ld["steer_axle_lb"] + ld["diesel_axle1_lb"] + ld["pod_axle2_lb"] + ld["trailer_tandems_lb"] == pytest.approx(80000)
    # near the legal 12k / 34k split (assumption, within ~15%)
    assert ld["steer_axle_lb"] == pytest.approx(12000, rel=0.15)
    assert ld["diesel_axle1_lb"] + ld["pod_axle2_lb"] == pytest.approx(34000, rel=0.15)
    light = sim.static_loads("light")
    assert light["axle2_left_lb"] == light["axle2_right_lb"]
    assert light["axle2_left_lb"] < ld["axle2_left_lb"]
    assert sim.static_loads("empty")["combo_lb"] < light["combo_lb"]


# ------------------------------------------------------------ split-mu comparison
@pytest.mark.parametrize("scenario", ["split_mu_wet_ice", "split_mu_dry_ice"])
def test_pods_reduce_slip_and_yaw_on_split_mu_light(scenario):
    res = sim.run_compare(scenario, "light", 45.0, record_every=20)
    b, p = res["baseline"]["summary"], res["pod"]["summary"]
    assert b["stopped"] and p["stopped"]
    # material reduction: at least 50% less peak axle-2 slip, at least 15% less peak yaw rate
    assert p["peak_slip_axle2"] < 0.5 * b["peak_slip_axle2"]
    assert p["peak_yaw_rate_deg_s"] < 0.85 * b["peak_yaw_rate_deg_s"]
    assert abs(p["final_heading_deg"]) < abs(b["final_heading_deg"])
    assert len(res["pod"]["series"]["t"]) > 10


def test_pods_hold_slip_near_target_uniform_wet():
    res = sim.run_compare("uniform_wet", "light", 45.0)
    p = res["pod"]["summary"]
    assert p["peak_slip_axle2"] < 0.20
    assert p["peak_yaw_rate_deg_s"] == pytest.approx(0.0, abs=1e-9)
    assert p["stopping_distance_ft"] < res["baseline"]["summary"]["stopping_distance_ft"]


def test_no_invented_torque_cap_and_scenario_cap_limits():
    res = sim.run_compare("uniform_dry", "light", 45.0)
    assert res["axle2_torque_cap_lbft"] is None
    assert "no hardware spec" in res["axle2_torque_cap_note"]
    capped = sim.run_compare("uniform_dry", "light", 45.0, axle2_torque_cap_lbft=500.0)
    assert max(capped["pod"]["series"]["axle2_left_torque_lbft"]) <= 500.0 + 1e-6
    assert "Scenario input" in capped["axle2_torque_cap_note"]
    assert res["soc_pct"] is None and res["soc_display"] == "\u2014"


def test_series_time_axis_is_1ms_integrated_and_recorded():
    res = sim.run_compare("uniform_wet", "light", 30.0, record_every=10)
    t = res["pod"]["series"]["t"]
    assert t[1] - t[0] == pytest.approx(0.010)
    assert sim.DT == 0.001


def test_cli_json(tmp_path):
    out = subprocess.run(["python3", os.path.join(HERE, "power_pod_sim.py"), "--scenario",
                          "split_mu_wet_ice", "--load", "light", "--speed-mph", "45", "--json",
                          "--summary-only"], capture_output=True, text=True, check=True)
    d = json.loads(out.stdout)
    assert d["soc_pct"] is None
    assert d["comparison"]["peak_slip_axle2_reduction_pct"] > 50


# ------------------------------------------------------------ DFW duty cycle
def test_fuel_math_matches_hybrid_mpg_note():
    f = dfw.fuel_savings(230.0, 250.0, 6.0, None, "all")
    assert f["baseline_gal_per_day"] == pytest.approx(38.333, abs=0.01)
    ins = f["bands"]["in_service"]["low"]
    assert ins["hybrid_mpg_est"] == pytest.approx(6.822)
    assert ins["gal_saved_per_day"] == pytest.approx(4.62, abs=0.01)
    city_lo, city_hi = f["bands"]["city"]["low"], f["bands"]["city"]["high"]
    assert city_lo["improvement_pct"] == pytest.approx(22.0)
    assert city_hi["improvement_pct"] == pytest.approx(30.0)
    assert city_lo["gal_saved_per_day"] < city_hi["gal_saved_per_day"]
    assert f["bands"]["highway"]["low"]["gal_saved_per_day"] == 0.0
    assert f["bands"]["highway"]["high"]["improvement_pct"] == pytest.approx(6.0)
    assert "usd_saved_per_day" not in ins   # no $/gal invented
    assert f["dfw_pd_city_case"]


def test_fuel_dollars_and_annual():
    f = dfw.fuel_savings(200.0, 250.0, 6.0, 4.0, "in_service")
    d = f["bands"]["in_service"]["low"]
    assert d["usd_saved_per_day"] == pytest.approx(d["gal_saved_per_day"] * 4.0)
    assert d["gal_saved_per_year"] == pytest.approx(d["gal_saved_per_day"] * 250.0)
    with pytest.raises(ValueError):
        dfw.fuel_savings(0, 250, 6)


def test_cube_weight_tax_threshold():
    # savings $30/day; penalty = 1500/2000 * 0.20 * 230 = $34.50 -> energy trailer
    t = dfw.cube_weight_tax(30.0, 1500.0, 0.20, 230.0)
    assert t["penalty_usd_per_day"] == pytest.approx(34.5)
    assert t["verdict_code"] == "energy_trailer"
    assert "dedicated energy trailer" in t["verdict"]
    # smaller loss: 500/2000*0.2*230 = $11.50 -> trip packs
    t2 = dfw.cube_weight_tax(30.0, 500.0, 0.20, 230.0)
    assert t2["verdict_code"] == "trip_packs"
    assert "Trip packs Soft-PASS" in t2["verdict"]
    # exact break-even counts as pays
    be_lb = 30.0 / (0.2 * 230.0) * 2000.0
    t3 = dfw.cube_weight_tax(30.0, be_lb, 0.20, 230.0)
    assert t3["verdict_code"] == "trip_packs"
    assert t3["breakeven_payload_lost_lb"] == pytest.approx(be_lb)
    # cube term
    t4 = dfw.cube_weight_tax(30.0, cube_lost_pct=10.0, revenue_per_load_usd=400.0)
    assert t4["penalty_usd_per_day"] == pytest.approx(40.0)
    assert t4["verdict_code"] == "energy_trailer"


def test_cube_weight_tax_missing_inputs_no_verdict():
    t = dfw.cube_weight_tax(None, None, None)
    assert t["verdict_code"] == "insufficient_input"
    t2 = dfw.cube_weight_tax(25.0)
    assert t2["verdict_code"] == "insufficient_input"


def test_carrier_csv_real_file():
    c = dfw.summarize_carriers()
    assert c["company_count"] == 10
    assert c["site_count"] == 34
    names = [e["company"] for e in c["companies"]]
    assert "Estes" in names and "GRAND SUBSET" not in names
    estes = next(e for e in c["companies"] if e["company"] == "Estes")
    assert estes["site_count"] == 4
    assert estes["total_row_trailer_doors"] == 544
    assert c["grand_subset"]["doors_published"] == 1707
    saia = next(e for e in c["companies"] if e["company"] == "Saia")
    assert saia["doors_published_sum_sites"] is None   # unpublished stays null


def test_carrier_csv_override_missing():
    with pytest.raises(FileNotFoundError):
        dfw.summarize_carriers("/nonexistent/DFW.csv")
    a = dfw.analyze(csv_path="/nonexistent/DFW.csv")
    assert "error" in a["carriers"]


def test_dfw_cli_json():
    out = subprocess.run(["python3", os.path.join(HERE, "dfw_duty_cycle.py"), "--json"],
                         capture_output=True, text=True, check=True)
    d = json.loads(out.stdout)
    assert d["carriers"]["company_count"] == 10
    assert d["cube_weight_tax"]["low"]["verdict_code"] == "insufficient_input"


# ------------------------------------------------------------ telemetry
@pytest.fixture
def chain():
    res = sim.run_compare("split_mu_wet_ice", "light", 45.0, record_every=100)
    return tel.build_chain(tel.frames_from_sim(res, "pod"))


def test_schema_file_matches_module_and_draft07():
    with open(os.path.join(HERE, "telemetry_schema.json"), encoding="utf-8") as f:
        s = json.load(f)
    assert s == tel.SCHEMA
    assert "draft-07" in s["$schema"]
    for k in ("event_id", "timestamp_utc", "unit_id", "fleet_class", "axle2_left_torque_lbft",
              "axle2_right_torque_lbft", "axle2_left_slip_ratio", "axle2_right_slip_ratio",
              "yaw_rate_deg_s", "control_loop_hz", "surface_mu_est_left", "surface_mu_est_right",
              "soc_pct", "hvil_ok", "regen_active", "prev_hash", "frame_hash"):
        assert k in s["required"]
    assert s["properties"]["fleet_class"]["enum"] == ["straight_diesel", "diesel_pod", "bev_semi_class"]
    assert s["properties"]["soc_pct"]["default"] is None


def test_frames_validate_and_soc_null_preserved(chain):
    assert len(chain) > 20
    for f in chain:
        assert tel.validate_frame(f) == []
        assert "soc_pct" in f and f["soc_pct"] is None
        assert f["hvil_ok"] is None
    assert tel.format_soc(None) == "\u2014"
    assert tel.format_soc(57.26) == "57.3%"
    line = json.dumps(chain[0])
    assert '"soc_pct": null' in line


def test_validator_rejects_bad_frames(chain):
    bad = dict(chain[0], fleet_class="tesla_semi")
    assert tel.validate_frame(bad)
    bad2 = dict(chain[0])
    del bad2["prev_hash"]
    assert tel.validate_frame(bad2)
    bad3 = dict(chain[0], soc_pct=140)
    assert tel.validate_frame(bad3)
    bad4 = dict(chain[0], regen_active="yes")
    assert tel.validate_frame(bad4)
    bad5 = dict(chain[0], volts=800)
    assert tel.validate_frame(bad5)


def test_chain_verifies(chain):
    v = tel.verify_chain(chain)
    assert v["ok"] and v["checked"] == len(chain)
    assert chain[0]["prev_hash"] == "0" * 64
    for a, b in zip(chain, chain[1:]):
        assert b["prev_hash"] == a["frame_hash"]


@pytest.mark.parametrize("field,value", [
    ("axle2_left_torque_lbft", 0.0),
    ("axle2_right_slip_ratio", 0.99),
    ("yaw_rate_deg_s", 42.0),
    ("soc_pct", 80.0),
    ("regen_active", False),
    ("unit_id", "OTHER"),
    ("timestamp_utc", "2026-12-21T00:00:09.000Z"),
    ("hvil_ok", True),
])
def test_any_mutation_breaks_chain(chain, field, value):
    m = copy.deepcopy(chain)
    i = len(m) // 2
    if m[i][field] == value:
        value = "CHANGED" if isinstance(value, str) else value
    m[i][field] = value
    v = tel.verify_chain(m)
    assert not v["ok"]
    assert v["bad_index"] == i


def test_removed_or_reordered_frame_breaks_chain(chain):
    m = copy.deepcopy(chain)
    del m[3]
    assert not tel.verify_chain(m)["ok"]
    m2 = copy.deepcopy(chain)
    m2[4], m2[5] = m2[5], m2[4]
    assert not tel.verify_chain(m2)["ok"]


def test_hash_is_sha256_of_canonical_body(chain):
    import hashlib
    f = chain[2]
    body = {k: v for k, v in f.items() if k != "frame_hash"}
    txt = tel.canonical_json(body)
    assert hashlib.sha256(txt.encode()).hexdigest() == f["frame_hash"]
    assert "250.000000" in tel.canonical_json({"control_loop_hz": 250.0})


# ------------------------------------------------------------ JS parity (optional, needs node)
@pytest.mark.skipif(shutil.which("node") is None, reason="node not installed")
def test_html_js_matches_python():
    r = subprocess.run(["node", os.path.join(HERE, "tools_parity_check.js")],
                       capture_output=True, text=True)
    assert r.returncode == 0, r.stdout + r.stderr
