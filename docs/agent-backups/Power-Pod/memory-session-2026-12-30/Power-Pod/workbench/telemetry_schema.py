#!/usr/bin/env python3
"""
Yard Software telemetry contract + tamper-evident SHA-256 hash-chain logger.

Yard Software consumes Power Pod torque / slip / module SOC (ROUTER-SPEC.txt).
SOC is a dash until logged: soc_pct is null (-> displayed as "—") until a real
BMS/module log frame populates it. Simulator frames never carry SOC.

Hash chain: frame_hash = SHA-256( canonical_json(frame without frame_hash) ),
where the frame includes prev_hash. Genesis prev_hash = 64 zeros.
Canonical text: keys sorted, JSON-quoted strings, numbers written with fixed
6 decimals, so Python and browser JavaScript hash exactly the same bytes.
"""
from __future__ import annotations

import argparse
import copy
import datetime as _dt
import hashlib
import json
import math
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
SCHEMA_PATH = os.path.join(HERE, "telemetry_schema.json")
GENESIS = "0" * 64
FLEET_CLASSES = ("straight_diesel", "diesel_pod", "bev_semi_class")
ROUND_DECIMALS = 6

SCHEMA = {
    "$schema": "http://json-schema.org/draft-07/schema#",
    "$id": "https://truck-electrification-network.local/power-pod/telemetry_schema.json",
    "title": "Power Pod -> Yard Software telemetry frame",
    "description": "Tamper-evident event frame. soc_pct null means no BMS/module log frame yet (display as dash).",
    "type": "object",
    "additionalProperties": False,
    "required": [
        "event_id", "timestamp_utc", "unit_id", "fleet_class",
        "axle2_left_torque_lbft", "axle2_right_torque_lbft",
        "axle2_left_slip_ratio", "axle2_right_slip_ratio",
        "yaw_rate_deg_s", "control_loop_hz",
        "surface_mu_est_left", "surface_mu_est_right",
        "soc_pct", "hvil_ok", "regen_active", "prev_hash", "frame_hash",
    ],
    "properties": {
        "event_id": {"type": "string", "minLength": 1},
        "timestamp_utc": {"type": "string", "pattern": "^\\d{4}-\\d{2}-\\d{2}T\\d{2}:\\d{2}:\\d{2}(\\.\\d{1,6})?Z$"},
        "unit_id": {"type": "string", "minLength": 1},
        "fleet_class": {"type": "string", "enum": list(FLEET_CLASSES)},
        "axle2_left_torque_lbft": {"type": ["number", "null"], "description": "Axle 2 left wheel torque, lb-ft; negative = braking/regen"},
        "axle2_right_torque_lbft": {"type": ["number", "null"]},
        "axle2_left_slip_ratio": {"type": ["number", "null"], "minimum": -1.5, "maximum": 1.5},
        "axle2_right_slip_ratio": {"type": ["number", "null"], "minimum": -1.5, "maximum": 1.5},
        "yaw_rate_deg_s": {"type": ["number", "null"]},
        "control_loop_hz": {"type": ["number", "null"], "minimum": 0},
        "surface_mu_est_left": {"type": ["number", "null"], "minimum": 0, "maximum": 1.5},
        "surface_mu_est_right": {"type": ["number", "null"], "minimum": 0, "maximum": 1.5},
        "soc_pct": {"type": ["number", "null"], "minimum": 0, "maximum": 100, "default": None,
                    "description": "null until a real BMS/module log frame arrives; display as —"},
        "hvil_ok": {"type": ["boolean", "null"], "default": None},
        "regen_active": {"type": "boolean"},
        "prev_hash": {"type": "string", "pattern": "^[0-9a-f]{64}$"},
        "frame_hash": {"type": "string", "pattern": "^[0-9a-f]{64}$"},
        "source": {"type": "string", "description": "optional provenance label, e.g. SIM (not a vehicle log)"},
    },
}


def write_schema(path=SCHEMA_PATH):
    with open(path, "w", encoding="utf-8") as f:
        json.dump(SCHEMA, f, indent=2, ensure_ascii=False)
        f.write("\n")
    return path


# ------------------------------------------------------------ validation
def _is_num(x):
    return isinstance(x, (int, float)) and not isinstance(x, bool) and math.isfinite(x)


def _type_ok(x, t):
    if t == "null":
        return x is None
    if t == "number":
        return _is_num(x)
    if t == "string":
        return isinstance(x, str)
    if t == "boolean":
        return isinstance(x, bool)
    if t == "object":
        return isinstance(x, dict)
    return False


def validate_frame(frame, schema=None):
    """Minimal draft-07 subset validator (stdlib). Returns list of errors."""
    import re
    schema = schema or SCHEMA
    errs = []
    if not isinstance(frame, dict):
        return ["frame is not an object"]
    props = schema["properties"]
    for k in schema.get("required", []):
        if k not in frame:
            errs.append("missing required field %s" % k)
    if schema.get("additionalProperties") is False:
        for k in frame:
            if k not in props:
                errs.append("unexpected field %s" % k)
    for k, v in frame.items():
        p = props.get(k)
        if p is None:
            continue
        types = p["type"] if isinstance(p["type"], list) else [p["type"]]
        if not any(_type_ok(v, t) for t in types):
            errs.append("%s: wrong type (expected %s)" % (k, "/".join(types)))
            continue
        if v is None:
            continue
        if "enum" in p and v not in p["enum"]:
            errs.append("%s: %r not in enum" % (k, v))
        if "minimum" in p and _is_num(v) and v < p["minimum"]:
            errs.append("%s: below minimum %s" % (k, p["minimum"]))
        if "maximum" in p and _is_num(v) and v > p["maximum"]:
            errs.append("%s: above maximum %s" % (k, p["maximum"]))
        if "minLength" in p and isinstance(v, str) and len(v) < p["minLength"]:
            errs.append("%s: too short" % k)
        if "pattern" in p and isinstance(v, str) and not re.match(p["pattern"], v):
            errs.append("%s: does not match pattern" % k)
    return errs


def format_soc(soc):
    """SOC display: dash until a real log frame populates it."""
    if soc is None:
        return "\u2014"
    return "%.1f%%" % float(soc)


# ------------------------------------------------------------ hash chain
def _canon(o):
    """Cross-language canonical text (identical in Python and browser JS):
    numbers -> fixed 6 decimals, strings -> JSON quoted, keys sorted."""
    if o is None:
        return "null"
    if isinstance(o, bool):
        return "true" if o else "false"
    if isinstance(o, int):
        return "%d.000000" % o
    if isinstance(o, float):
        if not math.isfinite(o):
            raise ValueError("non-finite number in frame")
        s = "%.6f" % o
        return "0.000000" if s == "-0.000000" else s
    if isinstance(o, str):
        return json.dumps(o, ensure_ascii=False)
    if isinstance(o, list):
        return "[" + ",".join(_canon(v) for v in o) + "]"
    if isinstance(o, dict):
        return "{" + ",".join(json.dumps(k, ensure_ascii=False) + ":" + _canon(o[k])
                              for k in sorted(o)) + "}"
    raise TypeError("unsupported type %r" % type(o))


def canonical_json(obj):
    return _canon(obj)


def compute_frame_hash(frame):
    body = {k: v for k, v in frame.items() if k != "frame_hash"}
    return hashlib.sha256(canonical_json(body).encode("utf-8")).hexdigest()


def build_chain(frames, genesis=GENESIS):
    out = []
    prev = genesis
    for fr in frames:
        f = copy.deepcopy(fr)
        f.pop("frame_hash", None)
        f["prev_hash"] = prev
        f["frame_hash"] = compute_frame_hash(f)
        prev = f["frame_hash"]
        out.append(f)
    return out


def verify_chain(frames, genesis=GENESIS):
    """Returns dict: ok, frames checked, first bad index and reason."""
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


# ------------------------------------------------------------ sample generation
def frames_from_sim(result, config="pod", unit_id="SIM-UNIT-01", start_utc=None,
                    fleet_class="diesel_pod"):
    """Build UNCHAINED frames from a power_pod_sim.run_compare result.
    soc_pct and hvil_ok stay null: a simulation is not a BMS log."""
    ser = result[config]["series"]
    loop_hz = 250.0 if config == "pod" else 20.0
    t0 = start_utc or _dt.datetime(2026, 12, 21, 0, 0, 0, tzinfo=_dt.timezone.utc)
    mu_l = _surface_mu(result["surface_left"])
    mu_r = _surface_mu(result["surface_right"])
    frames = []
    for i, t in enumerate(ser["t"]):
        ts = t0 + _dt.timedelta(seconds=t)
        tl = ser["axle2_left_torque_lbft"][i]
        tr = ser["axle2_right_torque_lbft"][i]
        frames.append({
            "event_id": "%s-%s-%05d" % (unit_id, config, i),
            "timestamp_utc": ts.strftime("%Y-%m-%dT%H:%M:%S.") + "%03dZ" % (ts.microsecond // 1000),
            "unit_id": unit_id,
            "fleet_class": fleet_class,
            "axle2_left_torque_lbft": -tl,   # braking shown negative
            "axle2_right_torque_lbft": -tr,
            "axle2_left_slip_ratio": ser["axle2_left_slip"][i],
            "axle2_right_slip_ratio": ser["axle2_right_slip"][i],
            "yaw_rate_deg_s": ser["yaw_rate_deg_s"][i],
            "control_loop_hz": loop_hz,
            "surface_mu_est_left": mu_l,
            "surface_mu_est_right": mu_r,
            "soc_pct": None,
            "hvil_ok": None,
            "regen_active": bool(config == "pod" and (tl > 0 or tr > 0)),
            "source": "SIM power_pod_sim.py (%s) - not a vehicle log" % config,
        })
    return frames


def _surface_mu(label):
    import power_pod_sim as sim
    for k, s in sim.SURFACES.items():
        if s["label"] == label:
            return s["mu_peak"]
    return None


def to_jsonl(frames):
    return "\n".join(json.dumps(f, ensure_ascii=False) for f in frames) + "\n"


def read_jsonl(path):
    with open(path, encoding="utf-8") as f:
        return [json.loads(line) for line in f if line.strip()]


def main(argv=None):
    ap = argparse.ArgumentParser(description="Yard Software telemetry contract / hash-chain logger")
    sub = ap.add_subparsers(dest="cmd")
    g = sub.add_parser("generate", help="generate chained frames from a sim run")
    g.add_argument("--scenario", default="split_mu_wet_ice")
    g.add_argument("--load", default="light")
    g.add_argument("--speed-mph", type=float, default=45.0)
    g.add_argument("--config", default="pod", choices=["pod", "baseline"])
    g.add_argument("--every-ms", type=int, default=100)
    g.add_argument("--out", default=None, help="write JSONL here")
    v = sub.add_parser("verify", help="verify a JSONL chain")
    v.add_argument("path")
    sub.add_parser("schema", help="write telemetry_schema.json")
    a = ap.parse_args(argv)
    if a.cmd == "schema" or a.cmd is None:
        print(write_schema())
        return 0
    if a.cmd == "generate":
        import power_pod_sim as sim
        res = sim.run_compare(a.scenario, a.load, a.speed_mph, record_every=a.every_ms)
        chain = build_chain(frames_from_sim(res, a.config))
        text = to_jsonl(chain)
        if a.out:
            with open(a.out, "w", encoding="utf-8") as f:
                f.write(text)
            print("wrote %d frames to %s" % (len(chain), a.out))
        else:
            sys.stdout.write(text)
        chk = verify_chain(chain)
        print("chain ok: %s, frames: %d, SOC: %s" % (chk["ok"], len(chain), format_soc(chain[0]["soc_pct"])),
              file=sys.stderr)
        return 0
    if a.cmd == "verify":
        chk = verify_chain(read_jsonl(a.path))
        print(json.dumps(chk))
        return 0 if chk["ok"] else 1
    return 2


if __name__ == "__main__":
    sys.exit(main())
