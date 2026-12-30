"""First-Believer Bay-62 cassette state machine and telemetry contract (Yard Software consumer).

Lamps (GEN1-PAD-SPEC.md), one set per cassette, on their own loop, not through HV:
  CONDUCTING green  watts may flow on that bay
  IDLE       dim    no gear, no watts
  WORN       amber  snap the cassette, no watts
  FAULT      red    do not use that segment, no watts
Ice is weather, not a lamp.

Hardware interlocks for CONDUCTING:
  left_foot_closed AND right_foot_closed   (both feet or no watts; cocked trailer)
  NOT on_seam                               (seam is dead rubber)
  NOT flooded_or_iced                       (flush pan drain / ice-clear)
  NOT worn                                  (wear counter below threshold)
  NOT faulted                               (fault latch clear)
Evaluation order: FAULT > WORN > CONDUCTING > IDLE.
"""
from __future__ import annotations

from dataclasses import dataclass, asdict
from typing import Dict, List, Optional

from .analogs import NOT_YET_KEYS, SPEC_PENDING

LAMPS = {
    "CONDUCTING": {"color": "green", "watts_may_flow": True, "meaning": "watts may flow on that bay"},
    "IDLE": {"color": "dim", "watts_may_flow": False, "meaning": "no gear, no watts"},
    "WORN": {"color": "amber", "watts_may_flow": False, "meaning": "snap the cassette, no watts"},
    "FAULT": {"color": "red", "watts_may_flow": False, "meaning": "do not use that segment, no watts"},
}

CONTRACT_VERSION = "bay-telemetry/v1"


@dataclass
class BayInputs:
    bay_id: int
    left_foot_closed: bool = False
    right_foot_closed: bool = False
    on_seam: bool = False
    flooded_or_iced: bool = False
    wear_count: int = 0
    wear_threshold: Optional[int] = None   # SPEC_REQUIRED (service-life cycles); None = threshold not set
    fault_latched: bool = False
    skin_pv_kw: float = 0.0                # trailer-skin PV available to this trailer's modules
    trailer_present: bool = False

    @property
    def worn(self) -> bool:
        return self.wear_threshold is not None and self.wear_count >= self.wear_threshold


def evaluate_bay(b: BayInputs) -> Dict:
    reasons: List[str] = []
    if b.fault_latched:
        state = "FAULT"
        reasons.append("fault latch set")
    elif b.worn:
        state = "WORN"
        reasons.append(f"wear counter {b.wear_count} >= threshold {b.wear_threshold}")
    else:
        ok = True
        if not (b.left_foot_closed and b.right_foot_closed):
            ok = False
            if b.left_foot_closed != b.right_foot_closed:
                reasons.append("cocked trailer: only one foot closed; both feet must close")
            else:
                reasons.append("no gear on cassette: both feet open")
        if b.on_seam:
            ok = False
            reasons.append("shoe on seam: seam is dead rubber")
        if b.flooded_or_iced:
            ok = False
            reasons.append("pan flooded or iced: plunger cannot compress (weather, not a lamp)")
        state = "CONDUCTING" if ok else "IDLE"
        if ok:
            reasons.append("both feet closed, off seam, pan clear, not worn, no fault")
    lamp = LAMPS[state]
    conducts = lamp["watts_may_flow"]
    # Skin PV feeds trailer snap-in modules regardless of pad state (pad may be IDLE/WORN/FAULT).
    skin_to_modules = b.skin_pv_kw if b.trailer_present else 0.0
    return {
        "contract": CONTRACT_VERSION,
        "bay_id": b.bay_id,
        "state": state,
        "lamp_color": lamp["color"],
        "watts_may_flow": conducts,
        "pad_watts_allowed": conducts,
        "bidirectional": conducts,   # loaded bay may pass watts either way when CONDUCTING
        "skin_pv_to_modules_kw": skin_to_modules,
        "lamp_loop": "own non-HV loop",
        "reasons": reasons,
        "inputs": asdict(b),
    }


def evaluate_run(bays: List[BayInputs]) -> Dict:
    """Each cassette is evaluated on its own inputs only: one dead bay cannot change a neighbor."""
    tel = [evaluate_bay(b) for b in bays]
    conducting = [t["bay_id"] for t in tel if t["state"] == "CONDUCTING"]
    isolated = [t["bay_id"] for t in tel if t["state"] in ("WORN", "FAULT")]
    return {
        "contract": CONTRACT_VERSION,
        "bays": tel,
        "conducting_bays": conducting,
        "isolated_bays": isolated,
        "run_alive": len(conducting) > 0,
        "note": "one bay WORN/FAULT isolates that bay only; neighbors and the door run stay",
    }


def isolation_check(target_bay: int = 62, neighbors=(61, 63), fault_kind: str = "FAULT",
                   n_doors: int = 201) -> Dict:
    """Neighbors loaded and healthy; target bay forced WORN or FAULT. Also a full
    n_doors run (EST door count) to show the run stays up."""
    def healthy(i: int) -> BayInputs:
        return BayInputs(i, left_foot_closed=True, right_foot_closed=True, trailer_present=True)

    ids = sorted(set([target_bay, *neighbors]))
    before = evaluate_run([healthy(i) for i in ids])
    bays = [healthy(i) for i in ids]
    for b in bays:
        if b.bay_id == target_bay:
            if fault_kind == "FAULT":
                b.fault_latched = True
            else:
                b.wear_threshold = 100
                b.wear_count = 100
    after = evaluate_run(bays)
    run = [healthy(i) for i in range(1, n_doors + 1)]
    for b in run:
        if b.bay_id == target_bay:
            if fault_kind == "FAULT":
                b.fault_latched = True
            else:
                b.wear_threshold = 100
                b.wear_count = 100
    full = evaluate_run(run)
    nb_states = {t["bay_id"]: t["state"] for t in after["bays"] if t["bay_id"] in neighbors}
    tgt = [t for t in after["bays"] if t["bay_id"] == target_bay][0]
    return {
        "fault_kind": fault_kind,
        "before": {t["bay_id"]: t["state"] for t in before["bays"]},
        "after": {t["bay_id"]: t["state"] for t in after["bays"]},
        "target_state": tgt["state"],
        "target_watts": tgt["watts_may_flow"],
        "neighbors_conducting": all(s == "CONDUCTING" for s in nb_states.values()),
        "full_run_doors": n_doors,
        "full_run_conducting": len(full["conducting_bays"]),
        "full_run_isolated": full["isolated_bays"],
        "pass": (tgt["state"] == fault_kind and not tgt["watts_may_flow"]
                  and all(s == "CONDUCTING" for s in nb_states.values())
                  and len(full["conducting_bays"]) == n_doors - 1),
    }


# Bench/field tape checklist: the 8 unmeasured items in GEN1-PAD-SPEC.md "Not yet".
TAPE_CHECKLIST = [
    ("pad_volts", "Measure pad in/out DC volts at bay 62 under load and backfeed (inherited class; record, do not pick)"),
    ("pad_amps_fault_current", "Measure per-bay amps and fault current after the contact patch + in-tube jumper are on the bench"),
    ("cassette_length", "Tape cassette length in inches (must be longer than the foot)"),
    ("gear_line_offset_53", "Tape gear-line offset from the dock wall for a 53-ft van AND a 28-ft pup"),
    ("frame_width_tape", "Tape left-to-right foot spacing (frame width) on a real van and a real pup"),
    ("sku_price", "Record SKU price only from a real quote (no invented price)"),
    ("service_life_cycles", "Run wear cycling on the prototype to get service-life cycles (sets WORN threshold)"),
    ("lateral_spacing_conductor", "Determine lateral spacing and conductor size from measured ampacity, drop and fault zone"),
]


def tape_checklist() -> List[Dict]:
    out = []
    for i, (key, task) in enumerate(TAPE_CHECKLIST, 1):
        p = SPEC_PENDING[key]
        out.append({"n": i, "item": p.name, "task": task, "value": p.value,
                    "unit": p.unit, "status": "UNMEASURED - SPEC pending"})
    assert tuple(k for k, _ in TAPE_CHECKLIST) == NOT_YET_KEYS
    return out


def bay62_interlock_matrix() -> List[Dict]:
    """Canonical First-Believer cases for bay 62."""
    base = dict(bay_id=62, trailer_present=True, skin_pv_kw=0.0)
    cases = [
        ("loaded, both feet closed, clear", dict(left_foot_closed=True, right_foot_closed=True)),
        ("cocked trailer, left foot only", dict(left_foot_closed=True, right_foot_closed=False)),
        ("cocked trailer, right foot only", dict(left_foot_closed=False, right_foot_closed=True)),
        ("no gear, both feet open", dict()),
        ("shoe on seam", dict(left_foot_closed=True, right_foot_closed=True, on_seam=True)),
        ("pan flooded / iced", dict(left_foot_closed=True, right_foot_closed=True, flooded_or_iced=True)),
        ("cassette worn", dict(left_foot_closed=True, right_foot_closed=True, wear_count=500, wear_threshold=500)),
        ("fault latched", dict(left_foot_closed=True, right_foot_closed=True, fault_latched=True)),
        ("fault latched and worn (FAULT wins)", dict(fault_latched=True, wear_count=900, wear_threshold=500)),
        ("pad IDLE but skin PV on trailer", dict(skin_pv_kw=1.2)),
    ]
    out = []
    for name, kw in cases:
        t = evaluate_bay(BayInputs(**{**base, **kw}))
        out.append({"case": name, **{k: t[k] for k in ("state", "lamp_color", "watts_may_flow",
                                                        "skin_pv_to_modules_kw")}, "reasons": t["reasons"]})
    return out
