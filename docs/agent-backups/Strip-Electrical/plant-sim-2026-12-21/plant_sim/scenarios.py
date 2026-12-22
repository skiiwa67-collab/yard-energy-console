"""Sample Fort Worth scenarios. Every site-specific size here is a TEST STAND-IN / SPEC PARAM;
analog values (Powerpack 2 4HR 55 kW / 66 A / 960 VDC, 548 kWh Semi pack, 22.0 MWh EST bank,
201 doors EST) are labeled in analogs.py."""
from __future__ import annotations

from .analogs import DFW_NODE_BANK_MWH, SEMI_PACK_KWH_STD
from .equalize import BankConfig, DayScenario, FleetConfig
from .pv_and_wallpacks import PVArray, SEASON_DATES, TrailerSkinPV, WallPackLighting

# Sample stand-ins (NOT a locked spec):
SAMPLE = {
    "roof_area_sqft": 150000.0,       # TEST STAND-IN roof PV area
    "roof_module_eff": 0.20,          # TEST STAND-IN
    "roof_derate": 0.85,              # TEST STAND-IN
    "wallpack_count": 201,            # one per door, TEST STAND-IN (doors = 201 EST)
    "wallpack_watts": 100.0,          # TEST STAND-IN LED wall pack
    "wallpack_pf": 0.95,              # TEST STAND-IN
    "unit_energy_kwh": 210.0,         # TEST STAND-IN per Powerpack 2 4HR analog (not in analog list)
    "loaded_bays": 40,                # TEST STAND-IN
    "idle_skin_trailers": 30,         # TEST STAND-IN
    "per_bay_pad_limit_kw": 25.0,     # TEST STAND-IN (pad amps SPEC pending)
    "trailer_skin_roof_sqft": 430.0,  # TEST STAND-IN 53-ft van roof skin
    "trailer_skin_side_sqft": 860.0,  # TEST STAND-IN 53-ft van two sides
    "skin_eff": 0.18,                 # TEST STAND-IN
}

AMBIENT = {  # TEST STAND-IN EST diurnal temps, deg F
    "summer": (99.0, 76.0),
    "winter": (57.0, 36.0),
}


def sample_day(season: str = "summer", **overrides) -> DayScenario:
    if season not in ("summer", "winter"):
        raise ValueError("season must be summer or winter")
    p = dict(SAMPLE)
    p.update(overrides)
    day_f, night_f = AMBIENT[season]
    roof = PVArray("rooftop PV", area_sqft=p["roof_area_sqft"], module_efficiency=p["roof_module_eff"],
                   derate=p["roof_derate"], tilt_deg=0.0)
    wp = WallPackLighting(int(p["wallpack_count"]), p["wallpack_watts"], p["wallpack_pf"])
    bank = BankConfig(energy_mwh=DFW_NODE_BANK_MWH.value, unit_energy_kwh=p["unit_energy_kwh"])
    skin = TrailerSkinPV("53-ft van", p["trailer_skin_roof_sqft"], p["trailer_skin_side_sqft"], p["skin_eff"])
    fleet = FleetConfig(loaded_bays=int(p["loaded_bays"]), idle_trailers_with_skin=int(p["idle_skin_trailers"]),
                        trailer_pack_kwh=SEMI_PACK_KWH_STD.value,
                        trailer_max_charge_kw=p["per_bay_pad_limit_kw"],
                        per_bay_pad_limit_kw=p["per_bay_pad_limit_kw"], skin=skin)
    return DayScenario(season, SEASON_DATES[season], day_f, night_f, roof, wp, bank, fleet)
