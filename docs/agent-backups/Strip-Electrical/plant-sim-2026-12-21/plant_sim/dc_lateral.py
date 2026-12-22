"""Parametric DC cassette-bus and lateral envelope solver.

Topology: one lateral lands on the cassette bus at a feed node. Bays tap the
cassette bus every ``bay_pitch_ft`` (PARAMETRIC -- the real pitch/spacing is
SPEC pending tape). Bay k (k = 1..N) sits k pitches from the feed, so segment k
carries the current of bays k..N.

Closed form (uniform per-bay current I, segment resistance r):
    V_drop(N)  = I * r * N (N + 1) / 2
    P_loss(N)  = I^2 * r * N (N + 1) (2 N + 1) / 6
    I_feed(N)  = N * I
with r = bus_ohm_per_kft * bay_pitch_ft / 1000  (x2 if round_trip, out + return).

Max bays per lateral = min(max N within voltage-drop limit, max N within ampacity).
The solver uses exact nodal summation and checks it against the closed form.
"""
from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Dict, Iterable, List, Optional

from .analogs import LateralSpecInputs, TEST_STAND_IN

FT_PER_KFT = 1000.0


@dataclass
class LateralResult:
    n_bays: int
    v_drop_v: float
    v_drop_pct: float
    line_loss_kw: float
    feed_amps: float
    delivered_kw: float
    loss_pct_of_delivered: float
    label: str = TEST_STAND_IN


def segment_resistance_ohm(p: LateralSpecInputs) -> float:
    r = p.bus_ohm_per_kft * p.bay_pitch_ft / FT_PER_KFT
    return 2.0 * r if p.round_trip else r


def solve_lateral(p: LateralSpecInputs, n_bays: int) -> LateralResult:
    """Exact nodal solution for N bays on one lateral (end-fed span)."""
    p.validate()
    if n_bays < 0:
        raise ValueError("n_bays must be >= 0")
    r = segment_resistance_ohm(p)
    i_bay = p.per_bay_amps
    v_drop = 0.0
    loss_w = 0.0
    for k in range(1, n_bays + 1):
        i_seg = (n_bays - k + 1) * i_bay
        v_drop += i_seg * r
        loss_w += i_seg * i_seg * r
    cf_v = i_bay * r * n_bays * (n_bays + 1) / 2.0
    cf_loss = i_bay ** 2 * r * n_bays * (n_bays + 1) * (2 * n_bays + 1) / 6.0
    if not (math.isclose(v_drop, cf_v, rel_tol=1e-12, abs_tol=1e-12)
            and math.isclose(loss_w, cf_loss, rel_tol=1e-12, abs_tol=1e-9)):
        raise AssertionError("nodal sum disagrees with closed form")
    delivered_kw = n_bays * i_bay * p.bus_vdc / 1000.0
    loss_kw = loss_w / 1000.0
    return LateralResult(
        n_bays=n_bays,
        v_drop_v=v_drop,
        v_drop_pct=100.0 * v_drop / p.bus_vdc,
        line_loss_kw=loss_kw,
        feed_amps=n_bays * i_bay,
        delivered_kw=delivered_kw,
        loss_pct_of_delivered=(100.0 * loss_kw / delivered_kw) if delivered_kw > 0 else 0.0,
        label=p.label,
    )


@dataclass
class EnvelopeResult:
    max_bays_by_vdrop: int
    max_bays_by_ampacity: int
    max_bays_per_lateral: int
    limiting: str
    at_limit: LateralResult
    label: str = TEST_STAND_IN


def max_bays_per_lateral(p: LateralSpecInputs, hard_cap: int = 100000) -> EnvelopeResult:
    p.validate()
    n_amp = int(math.floor(p.lateral_ampacity_a / p.per_bay_amps + 1e-12))
    n_v = 0
    n = 1
    while n <= hard_cap:
        if solve_lateral(p, n).v_drop_pct <= p.max_vdrop_pct + 1e-12:
            n_v = n
            n += 1
        else:
            break
    best = min(n_v, n_amp)
    if n_v < n_amp:
        limiting = "voltage drop"
    elif n_amp < n_v:
        limiting = "ampacity"
    else:
        limiting = "voltage drop = ampacity"
    return EnvelopeResult(n_v, n_amp, best, limiting, solve_lateral(p, best), p.label)


def laterals_needed_for_doors(doors: int, max_bays: int, feed: str = "end") -> Optional[int]:
    """Roll-up helper. feed='end' -> one span per lateral; feed='center' -> a lateral
    feeds a span each way, so up to 2x bays (each span still limited by the envelope)."""
    if max_bays <= 0:
        return None
    per = max_bays * (2 if feed == "center" else 1)
    return int(math.ceil(doors / per))


def sensitivity_sweep(base: LateralSpecInputs, sweep: Dict[str, Iterable[float]]) -> List[dict]:
    """Vary one parametric input at a time around ``base``.
    Output rows are PARAMETRIC SWEEP -- NOT A LOCKED SPEC."""
    rows: List[dict] = []
    for name, values in sweep.items():
        if not hasattr(base, name):
            raise KeyError(name)
        for v in values:
            kw = dict(base.__dict__)
            kw[name] = v
            p = LateralSpecInputs(**kw)
            env = max_bays_per_lateral(p)
            at = env.at_limit
            rows.append({
                "varied": name,
                "value": v,
                "max_bays_vdrop": env.max_bays_by_vdrop,
                "max_bays_ampacity": env.max_bays_by_ampacity,
                "max_bays": env.max_bays_per_lateral,
                "limiting": env.limiting,
                "span_ft": at.n_bays * p.bay_pitch_ft,
                "v_drop_v": at.v_drop_v,
                "v_drop_pct": at.v_drop_pct,
                "loss_kw": at.line_loss_kw,
                "feed_a": at.feed_amps,
                "label": "PARAMETRIC SWEEP -- NOT A LOCKED SPEC",
            })
    return rows


def format_sweep(rows: List[dict]) -> str:
    hdr = (f"{'varied':<20}{'value':>10}{'N_vdrop':>9}{'N_amp':>7}{'N_max':>7}  "
           f"{'limiting':<16}{'span ft':>9}{'Vdrop V':>9}{'Vdrop %':>9}{'loss kW':>9}{'feed A':>8}")
    out = ["PARAMETRIC SWEEP -- NOT A LOCKED SPEC (all inputs TEST STAND-IN / SPEC PARAM)", hdr,
           "-" * len(hdr)]
    for r in rows:
        out.append(f"{r['varied']:<20}{r['value']:>10g}{r['max_bays_vdrop']:>9d}{r['max_bays_ampacity']:>7d}"
                   f"{r['max_bays']:>7d}  {r['limiting']:<16}{r['span_ft']:>9.1f}{r['v_drop_v']:>9.2f}"
                   f"{r['v_drop_pct']:>9.3f}{r['loss_kw']:>9.3f}{r['feed_a']:>8.1f}")
    return "\n".join(out)
