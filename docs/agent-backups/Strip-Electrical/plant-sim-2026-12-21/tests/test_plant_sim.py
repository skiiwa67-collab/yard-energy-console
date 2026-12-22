"""Automated tests for the DFW Node plant sim. Run: .venv/bin/python -m pytest -q tests
(or python3 -m unittest discover -s tests)."""
import ast
import datetime as dt
import math
import re
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from plant_sim import analogs  # noqa: E402
from plant_sim.analogs import LateralSpecInputs  # noqa: E402
from plant_sim.bay62_state import (BayInputs, evaluate_bay, evaluate_run, isolation_check,  # noqa: E402
                                   tape_checklist)
from plant_sim.dc_lateral import max_bays_per_lateral, sensitivity_sweep, solve_lateral  # noqa: E402
from plant_sim.equalize import simulate_day  # noqa: E402
from plant_sim.pv_and_wallpacks import (PVArray, SEASON_DATES, TrailerSkinPV, WallPackLighting,  # noqa: E402
                                        clear_sky, clock_of_solar_noon, sun_events,
                                        three_phase_line_current_a)
from plant_sim.scenarios import sample_day  # noqa: E402


class TestDCLateral(unittest.TestCase):
    def setUp(self):
        # TEST STAND-IN / SPEC PARAM
        self.p = LateralSpecInputs(bus_vdc=960.0, per_bay_amps=50.0, bus_ohm_per_kft=0.05,
                                   bay_pitch_ft=12.0, max_vdrop_pct=3.0, lateral_ampacity_a=600.0)

    def test_hand_calc_round_trip(self):
        # r_seg = 2 * 0.05 * 12/1000 = 0.0012 ohm; N=10, I=50
        # Vdrop = 50*0.0012*10*11/2 = 3.30 V ; loss = 2500*0.0012*10*11*21/6 = 1155 W
        r = solve_lateral(self.p, 10)
        self.assertAlmostEqual(r.v_drop_v, 3.30, places=9)
        self.assertAlmostEqual(r.v_drop_pct, 3.30 / 960.0 * 100.0, places=9)
        self.assertAlmostEqual(r.line_loss_kw, 1.155, places=9)
        self.assertAlmostEqual(r.feed_amps, 500.0, places=9)

    def test_hand_calc_one_way(self):
        p = LateralSpecInputs(**{**self.p.__dict__, "round_trip": False})
        r = solve_lateral(p, 10)
        self.assertAlmostEqual(r.v_drop_v, 1.65, places=9)
        self.assertAlmostEqual(r.line_loss_kw, 0.5775, places=9)

    def test_closed_form_many_n(self):
        rr = 2 * 0.05 * 12 / 1000
        for n in range(0, 40):
            res = solve_lateral(self.p, n)
            self.assertAlmostEqual(res.v_drop_v, 50 * rr * n * (n + 1) / 2, places=9)
            self.assertAlmostEqual(res.line_loss_kw, 2500 * rr * n * (n + 1) * (2 * n + 1) / 6 / 1000, places=9)

    def test_envelope_limits(self):
        env = max_bays_per_lateral(self.p)
        # ampacity: floor(600/50) = 12
        self.assertEqual(env.max_bays_by_ampacity, 12)
        # vdrop: 50*0.0012*N(N+1)/2 / 960 *100 <= 3 -> N(N+1) <= 960; N=30 -> 930, N=31 -> 992
        self.assertEqual(env.max_bays_by_vdrop, 30)
        self.assertEqual(env.max_bays_per_lateral, 12)
        self.assertEqual(env.limiting, "ampacity")

    def test_sweep_labeled(self):
        rows = sensitivity_sweep(self.p, {"per_bay_amps": [25.0, 66.0]})
        self.assertTrue(all(r["label"] == "PARAMETRIC SWEEP -- NOT A LOCKED SPEC" for r in rows))
        self.assertEqual(rows[1]["max_bays_ampacity"], 9)  # floor(600/66)

    def test_spec_required_rejected(self):
        with self.assertRaises(ValueError):
            solve_lateral(LateralSpecInputs(None, 50, 0.05, 12, 3, 600), 3)


class TestWallPacks(unittest.TestCase):
    def test_three_phase_current(self):
        p_kw, pf = 20.1, 0.95
        expect = 20100.0 / (math.sqrt(3) * 480.0 * pf)
        self.assertAlmostEqual(three_phase_line_current_a(p_kw, 480.0, pf), expect, places=12)
        self.assertAlmostEqual(three_phase_line_current_a(p_kw, 480.0, pf), 25.448992128753243, places=9)
        self.assertAlmostEqual(three_phase_line_current_a(100.0, 480.0, 1.0),
                               100000.0 / (math.sqrt(3) * 480.0), places=12)

    def test_dusk_to_dawn(self):
        wp = WallPackLighting(201, 100.0, 0.95)
        d = SEASON_DATES["winter"]
        ev = sun_events(d)
        self.assertEqual(wp.load_kw(ev["sunrise_clock_h"] - 0.5, d), wp.rated_kw())
        self.assertEqual(wp.load_kw(12.0, d), 0.0)
        self.assertEqual(wp.load_kw(ev["sunset_clock_h"] + 0.5, d), wp.rated_kw())
        self.assertGreater(wp.line_current_a(0.0, d), 0.0)


class TestSolar(unittest.TestCase):
    def daily_ghi(self, d):
        return sum(clear_sky(h / 12.0, d)["ghi_w_m2"] for h in range(24 * 12)) / 12.0

    def test_summer_gt_winter(self):
        s = self.daily_ghi(SEASON_DATES["summer"])
        w = self.daily_ghi(SEASON_DATES["winter"])
        self.assertGreater(s, w)
        self.assertGreater(sun_events(SEASON_DATES["summer"])["day_length_h"],
                           sun_events(SEASON_DATES["winter"])["day_length_h"])

    def test_zero_at_night(self):
        for season in ("summer", "winter"):
            d = SEASON_DATES[season]
            for h in (0.0, 1.0, 3.0, 23.0, 23.5):
                c = clear_sky(h, d)
                self.assertEqual(c["ghi_w_m2"], 0.0)
                self.assertEqual(c["poa_w_m2"], 0.0)

    def test_symmetric_around_solar_noon(self):
        for season in ("summer", "winter"):
            d = SEASON_DATES[season]
            noon = clock_of_solar_noon(d.timetuple().tm_yday)
            for off in (0.5, 1.0, 2.0, 3.0, 4.0):
                a = clear_sky(noon - off, d)["ghi_w_m2"]
                b = clear_sky(noon + off, d)["ghi_w_m2"]
                self.assertAlmostEqual(a, b, places=6)
                t = clear_sky(noon - off, d, tilt_deg=20.0)["poa_w_m2"]
                u = clear_sky(noon + off, d, tilt_deg=20.0)["poa_w_m2"]
                self.assertAlmostEqual(t, u, places=6)

    def test_declination_solstices(self):
        from plant_sim.pv_and_wallpacks import declination_deg, day_of_year
        self.assertAlmostEqual(declination_deg(day_of_year(SEASON_DATES["summer"])), 23.45, places=2)
        self.assertAlmostEqual(declination_deg(day_of_year(SEASON_DATES["winter"])), -23.45, places=2)

    def test_sunrise_sunset_reasonable(self):
        # Fort Worth published approx: summer solstice sunrise ~6:20 AM CDT (= 5:20 CST), winter ~7:28 AM CST
        s = sun_events(SEASON_DATES["summer"])
        w = sun_events(SEASON_DATES["winter"])
        self.assertAlmostEqual(s["sunrise_clock_h"], 5.33, delta=0.15)
        self.assertAlmostEqual(w["sunrise_clock_h"], 7.47, delta=0.15)

    def test_pv_units_and_temp(self):
        pv = PVArray("t", area_sqft=1000.0, module_efficiency=0.2)
        d = SEASON_DATES["summer"]
        hot = pv.ac_or_dc_kw(12.5, d, 100.0)["kw"]
        cold = pv.ac_or_dc_kw(12.5, d, 40.0)["kw"]
        self.assertGreater(cold, hot)
        self.assertEqual(pv.ac_or_dc_kw(1.0, d, 70.0)["kw"], 0.0)


class TestEqualize(unittest.TestCase):
    def test_conservation_summer_winter(self):
        for season in ("summer", "winter"):
            m = simulate_day(sample_day(season))["summary"]
            stored = m["delta_bank_kwh"] + m["delta_trailers_kwh"] + m["skin_idle_modules_kwh"]
            self.assertAlmostEqual(stored, m["delta_stored_kwh"], places=9)
            # out = wall packs + conversion/path losses + curtailed
            self.assertLess(abs(m["energy_in_kwh"] - m["energy_out_kwh"] - stored), 1e-6)
            self.assertLess(m["max_hourly_balance_err_kwh"], 1e-6)
            self.assertTrue(m["conservation_ok"])

    def test_soc_bounds_and_limits(self):
        for season in ("summer", "winter"):
            s = sample_day(season)
            res = simulate_day(s)
            for x in res["hours"]:
                self.assertGreaterEqual(x["bank_soc"], s.bank.soc_min - 1e-12)
                self.assertLessEqual(x["bank_soc"], s.bank.soc_max + 1e-12)
                flow = (x["pv_to_bank_kwh"] + x["bank_to_wallpack_kwh"] + x["bank_to_trailers_kwh"])
                self.assertLessEqual(flow, res["summary"]["bank_power_kw"] + 1e-9)
                pad = x["bank_to_trailers_kwh"] + x["trailers_to_bank_kwh"] + x["pv_to_trailers_kwh"]
                self.assertLessEqual(pad, s.fleet.loaded_bays * s.fleet.per_bay_pad_limit_kw + 1e-9)

    def test_ac_drop_never_charges_fleet(self):
        m = simulate_day(sample_day("winter"))["summary"]
        self.assertFalse(m["ac_drop_alone_can_charge_fleet"])
        self.assertEqual(m["fleet_need_covered_by_ac_drop_kwh"], 0.0)

    def test_unit_limit_analog(self):
        from plant_sim.equalize import unit_power_limit_kw
        self.assertEqual(unit_power_limit_kw(), 55.0)

    def test_skin_pv_feeds_idle_trailers(self):
        s = sample_day("summer")
        s.fleet.loaded_bays = 0
        m = simulate_day(s)["summary"]
        self.assertGreater(m["skin_idle_modules_kwh"], 0.0)

    def test_low_sun_winter_stress_conservation(self):
        s = sample_day("winter", roof_area_sqft=20000.0, loaded_bays=80)
        m = simulate_day(s)["summary"]
        self.assertLess(abs(m["conservation_residual_kwh"]), 1e-6)


class TestBay62(unittest.TestCase):
    def loaded(self, **kw):
        base = dict(bay_id=62, left_foot_closed=True, right_foot_closed=True, trailer_present=True)
        base.update(kw)
        return BayInputs(**base)

    def test_conducting(self):
        t = evaluate_bay(self.loaded())
        self.assertEqual((t["state"], t["lamp_color"], t["watts_may_flow"]), ("CONDUCTING", "green", True))

    def test_cocked_one_foot_idle(self):
        for kw in (dict(left_foot_closed=True, right_foot_closed=False),
                   dict(left_foot_closed=False, right_foot_closed=True)):
            t = evaluate_bay(self.loaded(**kw))
            self.assertEqual(t["state"], "IDLE")
            self.assertEqual(t["lamp_color"], "dim")
            self.assertFalse(t["watts_may_flow"])

    def test_seam_idle(self):
        t = evaluate_bay(self.loaded(on_seam=True))
        self.assertEqual(t["state"], "IDLE")
        self.assertFalse(t["watts_may_flow"])

    def test_flooded_idle(self):
        t = evaluate_bay(self.loaded(flooded_or_iced=True))
        self.assertEqual(t["state"], "IDLE")

    def test_worn_fault(self):
        self.assertEqual(evaluate_bay(self.loaded(wear_count=10, wear_threshold=10))["state"], "WORN")
        self.assertEqual(evaluate_bay(self.loaded(fault_latched=True))["state"], "FAULT")
        self.assertEqual(evaluate_bay(self.loaded(fault_latched=True, wear_count=10, wear_threshold=10))["state"], "FAULT")

    def test_single_fault_isolates_only_that_bay(self):
        for kind in ("FAULT", "WORN"):
            r = isolation_check(fault_kind=kind)
            self.assertTrue(r["pass"])
            self.assertEqual(r["after"][61], "CONDUCTING")
            self.assertEqual(r["after"][63], "CONDUCTING")
            self.assertEqual(r["after"][62], kind)
            self.assertEqual(r["full_run_conducting"], 200)

    def test_skin_pv_when_pad_idle(self):
        t = evaluate_bay(BayInputs(62, trailer_present=True, skin_pv_kw=1.5))
        self.assertEqual(t["state"], "IDLE")
        self.assertFalse(t["watts_may_flow"])
        self.assertEqual(t["skin_pv_to_modules_kw"], 1.5)
        skin = TrailerSkinPV("53-ft van", 430.0, 860.0, 0.18)
        self.assertGreater(skin.kw(12.5, SEASON_DATES["summer"], 95.0), 0.0)
        pup = TrailerSkinPV("28-ft pup", 230.0, 450.0, 0.18)
        self.assertGreater(pup.kw(12.5, SEASON_DATES["summer"], 95.0), 0.0)

    def test_tape_checklist_8(self):
        c = tape_checklist()
        self.assertEqual(len(c), 8)
        self.assertTrue(all(x["value"] is None for x in c))


class TestSpecGuard(unittest.TestCase):
    def test_spec_pending_values_none(self):
        for k, p in analogs.SPEC_PENDING.items():
            self.assertIsNone(p.value, k)
            self.assertEqual(p.label, analogs.SPEC_REQUIRED)

    def test_no_invented_pad_constants(self):
        src = (ROOT / "plant_sim" / "analogs.py").read_text()
        tree = ast.parse(src)
        banned = re.compile(r"(pad_v|pad_a|awg|spacing|cassette_len|band_width|offset|diameter|price|cost|usd)", re.I)
        for node in ast.walk(tree):
            if isinstance(node, (ast.Assign, ast.AnnAssign)):
                targets = node.targets if isinstance(node, ast.Assign) else [node.target]
                for t in targets:
                    if isinstance(t, ast.Name) and banned.search(t.id):
                        self.fail(f"banned constant name {t.id} in analogs.py")
        # every numeric literal in analogs.py must be an allowed published analog / EST / geometry value
        allowed = {0, 960, 66, 55, 1230, 480, 3, 822, 548, 180, 1000, 1500, 1100, 10, 12, 14, 17, 19,
                   32.8, 97.3, -97.3, 90.0, -90.0, 201, 22.0}
        for node in ast.walk(tree):
            if isinstance(node, ast.Constant) and isinstance(node.value, (int, float)) \
                    and not isinstance(node.value, bool):
                self.assertIn(node.value, allowed, f"unexpected numeric literal {node.value} in analogs.py")
            if isinstance(node, ast.UnaryOp) and isinstance(node.op, ast.USub):
                pass
        self.assertNotRegex(src, r"\$\s*\d")
        self.assertNotRegex(src, r"(?i)tesla\s+(po|purchase)")

    def test_no_metric_only_units_in_cli_outputs(self):
        # outputs use US units; W/m^2 may appear internally but CLI prints kW/kWh/ft
        import subprocess
        out = subprocess.run([sys.executable, str(ROOT / "cli.py"), "lateral-sweep"],
                             capture_output=True, text=True, cwd=ROOT).stdout
        self.assertIn("ft", out)
        self.assertNotRegex(out, r"\b(km|metres|meters)\b")


if __name__ == "__main__":
    unittest.main()
