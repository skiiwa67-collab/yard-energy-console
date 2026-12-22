"""Labeled constants and parameter containers for the DFW Node plant sim.

Rule (GEN1-PAD-SPEC.md + project-context.json): inherited voltage CLASS and
published analogs only. Every pad hardware number that needs a tape/bench
measurement is SPEC_REQUIRED with value None. Nothing here locks a pad V, A,
AWG, lateral spacing, cassette length, band width, wall offset, shoe diameter
or price.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Optional

PUBLISHED_ANALOG = "PUBLISHED ANALOG"
EST = "EST"
SPEC_REQUIRED = "SPEC_REQUIRED"
TEST_STAND_IN = "TEST STAND-IN / SPEC PARAM"
TYPICAL_NOT_THIS_ROOF = "typical, not this roof"


@dataclass(frozen=True)
class Param:
    name: str
    value: Optional[float]
    unit: str
    label: str
    note: str = ""

    def display(self) -> str:
        if self.value is None:
            return f"{self.name}: SPEC pending ({self.label})"
        return f"{self.name}: {self.value:g} {self.unit} [{self.label}]"


# ---------------------------------------------------------------- published analogs
POWERPACK_2_4HR_VDC_MAX = Param("Powerpack 2 4HR DC max", 960, "VDC", PUBLISHED_ANALOG,
                                "building powerpack analog; pad inherits this DC class")
POWERPACK_2_4HR_A = Param("Powerpack 2 4HR current", 66, "A", PUBLISHED_ANALOG,
                          "closest published building analog for per-unit current")
POWERPACK_2_4HR_KW = Param("Powerpack 2 4HR power", 55, "kW", PUBLISHED_ANALOG)
MEGAPACK_VDC_MAX = Param("Megapack (original) DC max", 960, "VDC", PUBLISHED_ANALOG)
MEGAPACK_2_VDC_MAX = Param("Megapack 2 / 2 XL DC max", 1230, "VDC", PUBLISHED_ANALOG, "<1230 VDC max")
SITE_AC_VAC = Param("Site AC interconnect", 480, "VAC", PUBLISHED_ANALOG,
                    "480 VAC 3-phase; this is NOT the pad")
SITE_AC_PHASES = 3
SEMI_PACK_KWH_LONG = Param("Semi-class pack (long)", 822, "kWh", PUBLISHED_ANALOG, "CARB published")
SEMI_PACK_KWH_STD = Param("Semi-class pack (standard)", 548, "kWh", PUBLISHED_ANALOG, "CARB published")
MEGACHARGER_VDC_MIN = Param("Megacharger/Basecharger DC min", 180, "VDC", PUBLISHED_ANALOG, "1000 V class analog")
MEGACHARGER_VDC_MAX = Param("Megacharger/Basecharger DC max", 1000, "VDC", PUBLISHED_ANALOG, "1000 V class analog")
MEGACHARGER_A_NOT_PAD = Param("Megacharger current (NOT pad current)", 1100, "A", PUBLISHED_ANALOG,
                             "Pad current is NOT the Megacharger 1100 A")
ROOF_PV_STRING_VDC_LOW = Param("Commercial rooftop PV string class (low)", 1000, "VDC", TYPICAL_NOT_THIS_ROOF)
ROOF_PV_STRING_VDC_HIGH = Param("Commercial rooftop PV string class (high)", 1500, "VDC", TYPICAL_NOT_THIS_ROOF)
JOST_CUSHION_FOOT_IN = (
    Param("Jost cushion foot (square)", 10, "in x 10 in", PUBLISHED_ANALOG),
    Param("Jost cushion foot (square)", 12, "in x 12 in", PUBLISHED_ANALOG),
)
JOST_LANDING_GEAR_TRAVEL_IN = tuple(
    Param("Jost landing-gear travel", v, "in", PUBLISHED_ANALOG) for v in (14, 17, 19)
)

# ---------------------------------------------------------------- site estimates
DFW_NODE_LAT_DEG = 32.8   # Fort Worth, TX (Estes Loop 820), deg N
DFW_NODE_LON_DEG = -97.3  # deg E (negative = west)
DFW_NODE_STD_MERIDIAN_DEG = -90.0  # US Central Standard Time meridian
DFW_NODE_DOORS = Param("DFW Node doors", 201, "doors", EST)
DFW_NODE_BANK_MWH = Param("DFW Node building powerpack bank", 22.0, "MWh", EST)

# ---------------------------------------------------------------- SPEC pending (never filled here)
SPEC_PENDING = {
    "pad_volts": Param("Pad volts", None, "VDC", SPEC_REQUIRED, "inherits powerpack DC class; not picked"),
    "pad_amps_fault_current": Param("Pad amps / fault current", None, "A", SPEC_REQUIRED,
                                    "waits on contact patch + in-tube jumper"),
    "cassette_length": Param("Cassette length", None, "in", SPEC_REQUIRED, "longer than the foot"),
    "gear_line_offset_53": Param("Gear-line offset from dock wall (53-ft van)", None, "ft", SPEC_REQUIRED),
    "gear_line_offset_pup": Param("Gear-line offset from dock wall (28-ft pup)", None, "ft", SPEC_REQUIRED),
    "frame_width_tape": Param("Frame-width tape (left/right foot spacing)", None, "ft", SPEC_REQUIRED),
    "sku_price": Param("SKU price", None, "USD", SPEC_REQUIRED),
    "service_life_cycles": Param("Service-life cycles", None, "cycles", SPEC_REQUIRED),
    "lateral_spacing_conductor": Param("Lateral spacing / conductor size", None, "ft / AWG", SPEC_REQUIRED),
    "band_width": Param("Band width (green to red)", None, "in", SPEC_REQUIRED),
    "round_shoe_diameter": Param("Round sand-foot diameter", None, "in", SPEC_REQUIRED),
}

# The exact 8 items of GEN1-PAD-SPEC.md "Not yet (do not fake these)".
NOT_YET_KEYS = (
    "pad_volts",
    "pad_amps_fault_current",
    "cassette_length",
    "gear_line_offset_53",  # spec line "Gear-line offset from the dock wall (53 and pup)" covers both
    "frame_width_tape",
    "sku_price",
    "service_life_cycles",
    "lateral_spacing_conductor",
)


# ---------------------------------------------------------------- user-supplied parametric inputs
@dataclass
class LateralSpecInputs:
    """User-supplied inputs for the DC lateral envelope. All are TEST STAND-IN / SPEC PARAM
    until the pad tape/bench numbers exist."""
    bus_vdc: float
    per_bay_amps: float
    bus_ohm_per_kft: float
    bay_pitch_ft: float
    max_vdrop_pct: float
    lateral_ampacity_a: float
    round_trip: bool = True
    label: str = TEST_STAND_IN

    def validate(self) -> None:
        for k in ("bus_vdc", "per_bay_amps", "bus_ohm_per_kft", "bay_pitch_ft",
                  "max_vdrop_pct", "lateral_ampacity_a"):
            v = getattr(self, k)
            if v is None:
                raise ValueError(f"{k} is SPEC_REQUIRED; supply a {TEST_STAND_IN} value")
            if v <= 0:
                raise ValueError(f"{k} must be > 0, got {v}")


@dataclass
class StandIn:
    """A labeled scenario input."""
    value: float
    unit: str
    label: str = TEST_STAND_IN
    note: str = ""


def spec_pending_table() -> str:
    lines = ["SPEC PENDING (not invented; tape/bench required):"]
    for p in SPEC_PENDING.values():
        lines.append(f"  - {p.display()}" + (f" -- {p.note}" if p.note else ""))
    return "\n".join(lines)


def analogs_table() -> str:
    items = [POWERPACK_2_4HR_VDC_MAX, POWERPACK_2_4HR_A, POWERPACK_2_4HR_KW, MEGAPACK_VDC_MAX,
             MEGAPACK_2_VDC_MAX, SITE_AC_VAC, SEMI_PACK_KWH_LONG, SEMI_PACK_KWH_STD,
             MEGACHARGER_VDC_MIN, MEGACHARGER_VDC_MAX, MEGACHARGER_A_NOT_PAD,
             ROOF_PV_STRING_VDC_LOW, ROOF_PV_STRING_VDC_HIGH, *JOST_CUSHION_FOOT_IN,
             *JOST_LANDING_GEAR_TRAVEL_IN, DFW_NODE_DOORS, DFW_NODE_BANK_MWH]
    out = []
    for p in items:
        s = p.display()
        if p is MEGAPACK_2_VDC_MAX:
            s = s.replace("1230 VDC", "<1230 VDC")
        out.append("  - " + s + (f" -- {p.note}" if p.note else ""))
    return "\n".join(out)
