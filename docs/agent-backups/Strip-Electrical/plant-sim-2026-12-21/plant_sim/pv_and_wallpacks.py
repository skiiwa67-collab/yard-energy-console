"""Fort Worth (Loop 820, 32.8 deg N) clear-sky solar model, rooftop & trailer-skin PV,
and 480 VAC 3-phase industrial wall-pack lighting.

Solar geometry (NOAA / Duffie-Beckman style, real formulas):
  declination   delta = 23.45 deg * sin(360/365 * (284 + n))
  equation of time EoT = 9.87 sin 2B - 7.53 cos B - 1.5 sin B  (minutes), B = 360/365 (n-81)
  solar time    = clock standard time + 4 min/deg * (lon - std_meridian) + EoT
  hour angle    omega = 15 deg * (solar time - 12)
  cos(zenith)   = sin(lat) sin(delta) + cos(lat) cos(delta) cos(omega)
  sunrise hour angle cos(omega_s) = -tan(lat) tan(delta); sunrise zenith 90.833 deg
Clear sky (Hottel 1976, 0 ft altitude, clear-day constants):
  a0 = 0.4237 - 0.00821*6^2 ; a1 = 0.5055 + 0.00595*6.5^2 ; k = 0.2711 + 0.01858*2.5^2
  tau_b = a0 + a1 exp(-k / cos z);  DNI = I0 tau_b;  tau_d = 0.271 - 0.294 tau_b; DHI = I0 cos z tau_d
Plane of array (isotropic sky, Liu-Jordan):
  POA = DNI cos(theta) + DHI (1+cos beta)/2 + GHI rho (1-cos beta)/2
All outputs are EST clear-sky model values, not measured irradiance.
"""
from __future__ import annotations

import datetime as _dt
import math
from dataclasses import dataclass
from typing import Dict, List, Optional

from .analogs import DFW_NODE_LAT_DEG, DFW_NODE_LON_DEG, DFW_NODE_STD_MERIDIAN_DEG, SITE_AC_VAC

SQFT_PER_SQM = 10.7639104
SOLAR_CONSTANT_W_M2 = 1367.0
SUNRISE_ZENITH_DEG = 90.833
GROUND_ALBEDO = 0.2  # EST typical

SEASON_DATES = {
    "summer": _dt.date(2026, 6, 21),
    "winter": _dt.date(2026, 12, 21),
    "spring": _dt.date(2026, 3, 20),
    "fall": _dt.date(2026, 9, 22),
}


def day_of_year(d: _dt.date) -> int:
    return d.timetuple().tm_yday


def declination_deg(n: int) -> float:
    return 23.45 * math.sin(math.radians(360.0 / 365.0 * (284 + n)))


def equation_of_time_min(n: int) -> float:
    b = math.radians(360.0 / 365.0 * (n - 81))
    return 9.87 * math.sin(2 * b) - 7.53 * math.cos(b) - 1.5 * math.sin(b)


def solar_time_hours(clock_hour: float, n: int, lon_deg: float = DFW_NODE_LON_DEG,
                     std_meridian_deg: float = DFW_NODE_STD_MERIDIAN_DEG) -> float:
    return clock_hour + (4.0 * (lon_deg - std_meridian_deg) + equation_of_time_min(n)) / 60.0


def clock_of_solar_noon(n: int) -> float:
    return 12.0 - (4.0 * (DFW_NODE_LON_DEG - DFW_NODE_STD_MERIDIAN_DEG) + equation_of_time_min(n)) / 60.0


def cos_zenith(lat_deg: float, delta_deg: float, omega_deg: float) -> float:
    la, de, om = map(math.radians, (lat_deg, delta_deg, omega_deg))
    return math.sin(la) * math.sin(de) + math.cos(la) * math.cos(de) * math.cos(om)


def sun_position(clock_hour: float, d: _dt.date, lat_deg: float = DFW_NODE_LAT_DEG) -> Dict[str, float]:
    n = day_of_year(d)
    delta = declination_deg(n)
    st = solar_time_hours(clock_hour, n)
    omega = 15.0 * (st - 12.0)
    cz = cos_zenith(lat_deg, delta, omega)
    cz = max(-1.0, min(1.0, cz))
    zen = math.degrees(math.acos(cz))
    return {"day_of_year": n, "declination_deg": delta, "solar_time_h": st,
            "hour_angle_deg": omega, "cos_zenith": cz, "zenith_deg": zen,
            "elevation_deg": 90.0 - zen}


def sun_events(d: _dt.date, lat_deg: float = DFW_NODE_LAT_DEG) -> Dict[str, float]:
    """Sunrise, sunset (clock standard time, hours) and day length."""
    n = day_of_year(d)
    delta = declination_deg(n)
    la, de = math.radians(lat_deg), math.radians(delta)
    cos_ws = (math.cos(math.radians(SUNRISE_ZENITH_DEG)) - math.sin(la) * math.sin(de)) / (math.cos(la) * math.cos(de))
    cos_ws = max(-1.0, min(1.0, cos_ws))
    ws = math.degrees(math.acos(cos_ws))
    noon = clock_of_solar_noon(n)
    rise = noon - ws / 15.0
    sset = noon + ws / 15.0
    return {"solar_noon_clock_h": noon, "sunrise_clock_h": rise, "sunset_clock_h": sset,
            "day_length_h": 2 * ws / 15.0}


def air_mass(zenith_deg: float) -> float:
    """Kasten-Young (1989) relative air mass."""
    if zenith_deg >= 90.0:
        return float("inf")
    return 1.0 / (math.cos(math.radians(zenith_deg)) + 0.50572 * (96.07995 - zenith_deg) ** -1.6364)


def extraterrestrial_normal_w_m2(n: int) -> float:
    return SOLAR_CONSTANT_W_M2 * (1.0 + 0.033 * math.cos(math.radians(360.0 * n / 365.0)))


def clear_sky(clock_hour: float, d: _dt.date, tilt_deg: float = 0.0, azimuth_deg: float = 180.0,
              lat_deg: float = DFW_NODE_LAT_DEG) -> Dict[str, float]:
    """Clear-sky irradiance. azimuth 180 = south-facing. Returns W/m^2 and W/sq ft."""
    sp = sun_position(clock_hour, d, lat_deg)
    n = int(sp["day_of_year"])
    cz = sp["cos_zenith"]
    out = dict(sp)
    out["air_mass"] = air_mass(sp["zenith_deg"])
    if cz <= 0.0 or sp["elevation_deg"] <= 0.0:
        out.update(dni_w_m2=0.0, dhi_w_m2=0.0, ghi_w_m2=0.0, poa_w_m2=0.0,
                   poa_w_sqft=0.0, ghi_w_sqft=0.0)
        return out
    i0 = extraterrestrial_normal_w_m2(n)
    a0 = 0.4237 - 0.00821 * 6.0 ** 2
    a1 = 0.5055 + 0.00595 * 6.5 ** 2
    k = 0.2711 + 0.01858 * 2.5 ** 2
    tau_b = a0 + a1 * math.exp(-k / cz)
    dni = i0 * tau_b
    tau_d = 0.271 - 0.294 * tau_b
    dhi = i0 * cz * tau_d
    ghi = dni * cz + dhi
    # angle of incidence on tilted surface
    la, de = math.radians(lat_deg), math.radians(sp["declination_deg"])
    be, az = math.radians(tilt_deg), math.radians(azimuth_deg)
    om = math.radians(sp["hour_angle_deg"])
    cos_t = (math.sin(de) * math.sin(la) * math.cos(be)
             - math.sin(de) * math.cos(la) * math.sin(be) * math.cos(az)
             + math.cos(de) * math.cos(la) * math.cos(be) * math.cos(om)
             + math.cos(de) * math.sin(la) * math.sin(be) * math.cos(az) * math.cos(om)
             + math.cos(de) * math.sin(be) * math.sin(az) * math.sin(om))
    cos_t = max(0.0, cos_t)
    poa = (dni * cos_t + dhi * (1 + math.cos(be)) / 2.0
           + ghi * GROUND_ALBEDO * (1 - math.cos(be)) / 2.0)
    out.update(dni_w_m2=dni, dhi_w_m2=dhi, ghi_w_m2=ghi, poa_w_m2=poa,
               poa_w_sqft=poa / SQFT_PER_SQM, ghi_w_sqft=ghi / SQFT_PER_SQM)
    return out


def f_to_c(f: float) -> float:
    return (f - 32.0) * 5.0 / 9.0


# ------------------------------------------------------------------ PV arrays
@dataclass
class PVArray:
    """Parametric PV array. Give area_sqft + module_efficiency, or kw_dc directly."""
    name: str
    area_sqft: Optional[float] = None
    module_efficiency: Optional[float] = None   # TEST STAND-IN
    kw_dc: Optional[float] = None
    derate: float = 0.85                        # TEST STAND-IN system derate (soiling, wiring, inverter)
    gamma_per_c: float = -0.0035                # TEST STAND-IN temp coefficient of power
    noct_f: float = 113.0                       # 45 deg C NOCT, TEST STAND-IN typical
    tilt_deg: float = 0.0
    azimuth_deg: float = 180.0
    label: str = "TEST STAND-IN / SPEC PARAM"

    def rated_kw_dc(self) -> float:
        if self.kw_dc is not None:
            return self.kw_dc
        if self.area_sqft is None or self.module_efficiency is None:
            raise ValueError(f"{self.name}: supply kw_dc or area_sqft + module_efficiency")
        # 1 kW/m^2 STC -> kW_dc = area_m2 * eff * 1 kW/m^2
        return self.area_sqft / SQFT_PER_SQM * self.module_efficiency

    def ac_or_dc_kw(self, clock_hour: float, d: _dt.date, ambient_f: float) -> Dict[str, float]:
        cs = clear_sky(clock_hour, d, self.tilt_deg, self.azimuth_deg)
        poa = cs["poa_w_m2"]
        if poa <= 0:
            return {"poa_w_m2": 0.0, "poa_w_sqft": 0.0, "cell_f": ambient_f, "kw": 0.0}
        t_cell_c = f_to_c(ambient_f) + (f_to_c(self.noct_f) - 20.0) / 800.0 * poa
        temp_factor = 1.0 + self.gamma_per_c * (t_cell_c - 25.0)
        kw = self.rated_kw_dc() * poa / 1000.0 * self.derate * max(0.0, temp_factor)
        return {"poa_w_m2": poa, "poa_w_sqft": poa / SQFT_PER_SQM,
                "cell_f": t_cell_c * 9.0 / 5.0 + 32.0, "kw": kw}


TRAILER_KINDS = ("53-ft van", "28-ft pup")  # kinds only; areas are parametric inputs


@dataclass
class TrailerSkinPV:
    """Trailer-skin PV: roof + side skin area (sq ft) on a 53-ft van or 28-ft pup.
    Feeds trailer snap-in modules even when the pad bay is IDLE."""
    kind: str
    roof_sqft: float
    side_sqft: float
    module_efficiency: float
    derate: float = 0.85
    side_fraction_of_roof_poa: float = 0.5  # TEST STAND-IN: vertical sides see less than roof plane
    label: str = "TEST STAND-IN / SPEC PARAM"

    def __post_init__(self) -> None:
        if self.kind not in TRAILER_KINDS:
            raise ValueError(f"kind must be one of {TRAILER_KINDS}")

    def kw(self, clock_hour: float, d: _dt.date, ambient_f: float) -> float:
        roof = PVArray(self.kind + " roof", self.roof_sqft, self.module_efficiency, derate=self.derate)
        side = PVArray(self.kind + " side", self.side_sqft, self.module_efficiency, derate=self.derate)
        return (roof.ac_or_dc_kw(clock_hour, d, ambient_f)["kw"]
                + self.side_fraction_of_roof_poa * side.ac_or_dc_kw(clock_hour, d, ambient_f)["kw"])


# ------------------------------------------------------------------ wall packs
def three_phase_line_current_a(p_kw: float, v_ll: float = SITE_AC_VAC.value, pf: float = 1.0) -> float:
    """I_L = P / (sqrt(3) * V_LL * PF)."""
    if v_ll <= 0 or not (0 < pf <= 1):
        raise ValueError("bad voltage or power factor")
    return p_kw * 1000.0 / (math.sqrt(3.0) * v_ll * pf)


@dataclass
class WallPackLighting:
    fixture_count: int
    watts_per_fixture: float
    power_factor: float = 0.95
    v_ll: float = SITE_AC_VAC.value
    dusk_offset_h: float = 0.0   # hours after sunset / before sunrise the photocell switches
    label: str = "TEST STAND-IN / SPEC PARAM"

    def rated_kw(self) -> float:
        return self.fixture_count * self.watts_per_fixture / 1000.0

    def is_on(self, clock_hour: float, d: _dt.date) -> bool:
        """Dusk-to-dawn: on from sunset to sunrise (sun below horizon)."""
        ev = sun_events(d)
        h = clock_hour % 24.0
        return not (ev["sunrise_clock_h"] + self.dusk_offset_h <= h < ev["sunset_clock_h"] - self.dusk_offset_h)

    def load_kw(self, clock_hour: float, d: _dt.date) -> float:
        return self.rated_kw() if self.is_on(clock_hour, d) else 0.0

    def line_current_a(self, clock_hour: float, d: _dt.date) -> float:
        kw = self.load_kw(clock_hour, d)
        return three_phase_line_current_a(kw, self.v_ll, self.power_factor) if kw > 0 else 0.0


def hourly_profile(d: _dt.date, fn, samples_per_hour: int = 6) -> List[float]:
    """Average of fn(clock_hour) over each of 24 clock hours (mid-point sub-samples).
    Clock hours are US Central *standard* time (no DST shift applied)."""
    out = []
    for h in range(24):
        s = 0.0
        for j in range(samples_per_hour):
            s += fn(h + (j + 0.5) / samples_per_hour)
        out.append(s / samples_per_hour)
    return out
