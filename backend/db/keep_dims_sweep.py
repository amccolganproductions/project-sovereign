"""keep_dims_sweep.py — how many keeps have rooms with no outside, and do the
derived blocks (db/keep_dims.py derived_blocks) stand every one of them.

NOT a probe (run_probes never picks it up): no world, no conn, no Kuzu. It
solves plans in memory — every archetype of every tier, forced, for N fake
rosters each (db.test_castle_plan.fake_manifest, as castle_grammar.sketch
does) — and optionally reads a world's cached plans (plain JSON, read-only).
Per plan it counts:

    orphans  roofed rooms at or above grade that no massing block holds
             (keep_dims.orphan_rooms: assign_rooms' own test; courts are
             never roofed), and the plans that have any; how many are
             shaped (yaw or poly) and how many TURNED off the axes past
             keep_dims.DERIVED_SKEW (never housed); cellar orphans (no
             outside, never derived); wall walks no block holds
    derived  the derived blocks served
    after    orphans left once the derived blocks are appended that keep_dims
             did not mean to leave (want 0); after_turned / after_upper the
             ones it left by design (keep_dims' `unhoused`: turned off the
             axes, or in a group with no room at grade)
    d_on_*   derived blocks overlapping an authored solid block, a court
             (at any storey: a room over a yard), another derived block

and, from a MIRROR of the settlement tier's keep builder
(game/src/render/settlementBuildings.ts keepMassing: faceOpen, gateOut, the
keep-door snap), what the appended blocks change in the draw of the
AUTHORED blocks:

    gate~    a gate block whose arch face the builder picks differently
    gate-x   ...and whose picked face is now built against another block
             (the arch would be hidden) — before and after
    door~    the keep door lands on a different block or face
    curtain key shift   plans whose curtain runs' shade keys move (keepMassing
             numbers the curtain runs after EVERY solid block, derived too)

The first three are under the OLD gateOut (gate_out: the opposite of the
first built-against face, even when that face is built against too — it hid
the arch of every gate held on both flanks). The "P" columns are the same
three under the rule keepMassing uses since 2026-09-24 (gate_out_proposed:
the opposite of a built-against face only when that face is open, else the
open face away from the centre); P gate~/P door~ compare authored vs served
massing under it, so they isolate what the derived blocks change.

Run from backend/ with the MAIN checkout's venv:

    ../backend/.venv/Scripts/python.exe -m db.keep_dims_sweep --n 20
        [--seed0 0] [--world <name or tier3 dir>] [--only h_plan,palace]
"""
from __future__ import annotations

import argparse
import glob
import json
import math
import os
import random
import sys

if __package__ in (None, ""):  # script mode
    sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from db import keep_dims as kd  # noqa: E402


# ---- MIRROR: settlementBuildings.ts keepMassing ------------------------------
FACE_N = ((1, 0), (-1, 0), (0, 1), (0, -1))


def _rect(b):
    return (b["x2"] - b["x1"], b["y2"] - b["y1"], (b["x1"] + b["x2"]) / 2, (b["y1"] + b["y2"]) / 2)


def _face_point(k, cx, cz, W, L, along, out=0.0):
    nx, nz = FACE_N[k]
    off = (W / 2 if k < 2 else L / 2) + out
    return (cx + nx * off, cz + along) if k < 2 else (cx + along, cz + nz * off)


def _is_cyl(b):
    return b.get("kind") == "tower" and b.get("shape") == "cyl"


def _inside(b, x, z):
    if _is_cyl(b):
        r = min(b["x2"] - b["x1"], b["y2"] - b["y1"]) / 2
        return math.hypot(x - (b["x1"] + b["x2"]) / 2, z - (b["y1"] + b["y2"]) / 2) < r
    return b["x1"] < x < b["x2"] and b["y1"] < z < b["y2"]


class _Keep:
    """keepMassing's reading of one massing list (the plan frame is the
    lot's local frame, so no Frame is needed)."""

    def __init__(self, massing):
        self.solid = [(i, b) for i, b in enumerate(massing) if b.get("kind") != "wall"]
        n = len(self.solid)
        self.mx = sum((b["x1"] + b["x2"]) / 2 for _i, b in self.solid) / n if n else 0.0
        self.mz = sum((b["y1"] + b["y2"]) / 2 for _i, b in self.solid) / n if n else 0.0

    def face_open(self, i, b, k, along=0.0):
        W, L, ox, oz = _rect(b)
        qx, qz = _face_point(k, ox, oz, W, L, along, 0.6)
        return not any(j != i and _inside(o, qx, qz) for j, o in self.solid)

    def gate_out(self, i, b):
        """The OLD rule (keepMassing before 2026-09-24), kept to measure
        what the fix changed."""
        for k in range(4):
            if not self.face_open(i, b, k):
                return k ^ 1
        W, L, ox, oz = _rect(b)
        dx, dz = ox - self.mx, oz - self.mz
        m = math.hypot(dx, dz) or 1.0
        dx, dz = dx / m, dz / m
        best, score = 0, -math.inf
        for k in range(4):
            sc = FACE_N[k][0] * dx + FACE_N[k][1] * dz
            if sc > score:
                best, score = k, sc
        return best

    def gate_out_proposed(self, i, b):
        """keepMassing's gateOut since 2026-09-24 (MIRROR): the face
        opposite one built against only when that face is itself open; else
        (free-standing, or held on both flanks: a gate in a range's middle, a
        curtain gatehouse between its drums) the OPEN face pointing away
        from the house's centre."""
        open_ = [self.face_open(i, b, k) for k in range(4)]
        for k in range(4):
            if not open_[k] and open_[k ^ 1]:
                return k ^ 1
        W, L, ox, oz = _rect(b)
        dx, dz = ox - self.mx, oz - self.mz
        m = math.hypot(dx, dz) or 1.0
        dx, dz = dx / m, dz / m
        best, score = 0, -math.inf
        for k in range(4):
            if not open_[k] and any(open_):
                continue
            sc = FACE_N[k][0] * dx + FACE_N[k][1] * dz
            if sc > score:
                best, score = k, sc
        return best

    def door(self, dp, proposed=False):
        best, at = math.inf, None
        for i, b in self.solid:
            if _is_cyl(b):
                continue
            W, L, ox, oz = _rect(b)
            g = self.gate_out_proposed if proposed else self.gate_out
            allow = [g(i, b)] if b.get("kind") == "gate" else [0, 1, 2, 3]
            margin = max(W, L) if b.get("kind") == "gate" else 1.6
            dx, dz = dp[0] - ox, dp[1] - oz
            s = None
            for k in range(4):
                ln = L if k < 2 else W
                nx, nz = FACE_N[k]
                off = W / 2 if k < 2 else L / 2
                along_raw = dz if k < 2 else dx
                across = dx * nx if k < 2 else dz * nz
                lim = max(0.0, ln / 2 - margin)
                along = max(-lim, min(lim, along_raw))
                if k not in allow or not self.face_open(i, b, k, along):
                    continue
                dist = math.hypot(across - off, along_raw - along) + (2 if across < off - 0.5 else 0)
                if s is None or dist < s[2]:
                    s = (k, along, dist)
            if s is not None and s[2] < best:
                best, at = s[2], (i, s[0], round(s[1], 2))
        return at


# ---- the count ----------------------------------------------------------------
def _above(rooms, grade):
    return [r for r in rooms if r.get("z", 0) >= grade]


def measure(plan):
    """One plan's row (see the module docstring)."""
    from shapely.geometry import box
    from db.castle_grammar.geometry import has_shape, shape_of
    from db.castle_grounds import keep_exterior_door
    from db.castle_tier import OUTDOOR_ROLES

    massing = plan.get("massing") or []
    if not massing:
        return None
    d = kd.keep_dims(plan)
    grade = d["grade"]
    roofed, walks = kd.orphan_rooms(plan)
    above = _above(roofed, grade)
    served = kd.shell_massing(plan, d)
    after_plan = dict(plan, massing=served)
    roofed2, _w2 = kd.orphan_rooms(after_plan)
    after = _above(roofed2, grade)
    n = len(massing)
    # What a derived block stands over that it should not: an authored solid
    # block (overlap past a wall's slack), a court (any storey's), another
    # derived block.
    courts = [shape_of(r) for r in plan.get("rooms") or [] if r.get("kind") in OUTDOOR_ROLES]
    solid = [box(b["x1"], b["y1"], b["x2"], b["y2"]) for b in massing if b.get("kind") != "wall"]
    dboxes = [box(b["x1"], b["y1"], b["x2"], b["y2"]) for b in served[n:]]
    on_block = on_court = on_derived = 0
    for i, db in enumerate(dboxes):
        on_block += any(db.intersection(s).area > 0.5 for s in solid)
        on_court += any(db.intersection(c).area > 1.0 for c in courts)
        on_derived += any(db.intersection(o).area > 0.05 for j, o in enumerate(dboxes) if j != i)
    unhoused = set(d.get("unhoused") or [])
    by_key = {r.get("key"): r for r in plan.get("rooms") or []}
    row = {
        "orphans": len(above),
        "shaped": sum(1 for r in above if has_shape(r)),
        "turned": sum(1 for r in above if kd.skew(r) > kd.DERIVED_SKEW),
        "cellar": len(roofed) - len(above),
        "walks": len(walks),
        "after": sum(1 for r in after if r.get("key") not in unhoused),
        "after_turned": sum(1 for k in unhoused if k in by_key and kd.skew(by_key[k]) > kd.DERIVED_SKEW),
        "after_upper": sum(1 for k in unhoused if k in by_key and kd.skew(by_key[k]) <= kd.DERIVED_SKEW),
        "derived": len(served) - n,
        "d_on_block": on_block, "d_on_court": on_court, "d_on_derived": on_derived,
        "names": sorted({r.get("name") or r.get("key") for r in above}),
        "gate_changed": 0, "gate_hidden_before": 0, "gate_hidden_after": 0, "door_changed": 0,
        "gate_hidden_proposed": 0, "gate_changed_proposed": 0, "door_changed_proposed": 0,
        "curtain_keys_shift": bool(len(served) > n and any(b.get("kind") == "wall" for b in massing)),
    }
    k0, k1 = _Keep(massing), _Keep(served)
    for i, b in enumerate(massing):
        if b.get("kind") != "gate":
            continue
        g0, g1 = k0.gate_out(i, b), k1.gate_out(i, b)
        row["gate_changed"] += g0 != g1
        row["gate_hidden_before"] += not k0.face_open(i, b, g0)
        row["gate_hidden_after"] += not k1.face_open(i, b, g1)
        p0, p1 = k0.gate_out_proposed(i, b), k1.gate_out_proposed(i, b)
        row["gate_hidden_proposed"] += not k1.face_open(i, b, p1)
        row["gate_changed_proposed"] += p0 != p1
    ent = plan.get("entrance") or {}
    if "x" in ent and "y" in ent:
        dp = keep_exterior_door((ent["x"], ent["y"]), massing)
        if dp is not None and k0.door(dp) != k1.door(dp):
            row["door_changed"] = 1
        if dp is not None and k0.door(dp, True) != k1.door(dp, True):
            row["door_changed_proposed"] = 1
    return row


def solve_forced(tier, fn, fort_id, manifest):
    """castle_grammar.assemble.solve with the archetype FORCED: the same
    seeds, the same pick draw, curtain, finish, audit and validate; None
    when every attempt fails."""
    from db.castle_grammar import assemble, curtain
    from db.castle_plan import validate_plan

    for attempt in range(assemble.RETRIES + 1):
        seed = assemble._seed_for(fort_id, attempt)
        rng = random.Random(seed)
        rng.random()   # assemble._pick_archetype's draw
        try:
            plan = fn(fort_id, manifest, {}, rng, seed, faith_id=None)
            curtain.wrap(plan, seed, manifest)
            assemble.finish(plan)
            problems = assemble.audit(plan, manifest) + validate_plan(plan)
        except Exception as exc:
            problems = [f"{type(exc).__name__}: {exc}"]
        if not problems:
            plan["attempt"] = attempt
            return plan
    return None


COLS = ("plans", "orph_plans", "orphans", "shaped", "turned", "cellar", "walks", "derived",
        "after", "after_turned", "after_upper", "d_on_block", "d_on_court", "d_on_derived",
        "gate~", "gate-x before", "gate-x after", "door~", "curtain key shift",
        "P gate~", "P gate-x", "P door~")


def _add(tot, row):
    tot["plans"] += 1
    tot["orph_plans"] += row["orphans"] > 0
    for k in ("orphans", "shaped", "turned", "cellar", "walks", "after", "after_turned", "after_upper",
              "derived", "d_on_block", "d_on_court", "d_on_derived"):
        tot[k] += row[k]
    tot["gate~"] += row["gate_changed"] > 0
    tot["gate-x before"] += row["gate_hidden_before"] > 0
    tot["gate-x after"] += row["gate_hidden_after"] > 0
    tot["door~"] += row["door_changed"]
    tot["curtain key shift"] += row["curtain_keys_shift"]
    tot["P gate~"] += row["gate_changed_proposed"] > 0
    tot["P gate-x"] += row["gate_hidden_proposed"] > 0
    tot["P door~"] += row["door_changed_proposed"]
    for nm in row["names"]:
        tot["_names"][nm] = tot["_names"].get(nm, 0) + 1


def _fresh():
    t = {c: 0 for c in COLS}
    t["_names"] = {}
    return t


def _print(rows):
    w = max(len(k) for k in rows) + 2
    print("".ljust(w) + " ".join(c.rjust(max(6, len(c))) for c in COLS))
    for k, t in rows.items():
        print(k.ljust(w) + " ".join(str(t[c]).rjust(max(6, len(c))) for c in COLS))


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--n", type=int, default=20)
    ap.add_argument("--seed0", type=int, default=0)
    ap.add_argument("--world", default=None)
    ap.add_argument("--only", default=None, help="comma list of archetype names")
    ap.add_argument("--json", default=None, help="write the per-plan rows here")
    a = ap.parse_args(argv)

    import contextlib
    import io
    from db.castle_grammar import assemble
    from db.test_castle_plan import fake_manifest

    only = set(a.only.split(",")) if a.only else None
    table, per_plan = {}, []
    for tier in sorted(assemble.REGISTRY):
        for name, _w, fn in assemble.archetypes_for(tier):
            if only and name not in only:
                continue
            key = f"T{tier} {name}"
            tot = _fresh()
            for k in range(a.n):
                seed = a.seed0 + k
                manifest = fake_manifest(tier, seed)
                with contextlib.redirect_stdout(io.StringIO()):
                    plan = solve_forced(tier, fn, f"sweep_{tier}_{name}_{seed}", manifest)
                row = measure(plan) if plan else None
                if row is None:
                    continue
                _add(tot, row)
                per_plan.append({"row": key, "seed": seed, **row})
            table[key] = tot
            print(f"  {key}: {tot['plans']} plans, {tot['orph_plans']} with orphans, after {tot['after']}",
                  flush=True)
    if a.world:
        from db.castle_grammar.sketch import resolve_plan_dir
        pdir = resolve_plan_dir(a.world)
        for path in sorted(glob.glob(os.path.join(pdir, "*_plan.json"))):
            with open(path, "r", encoding="utf-8") as f:
                plan = json.load(f)
            row = measure(plan)
            if row is None:
                continue
            key = f"world T{plan.get('tier')} {plan.get('archetype')}"
            table.setdefault(key, _fresh())
            _add(table[key], row)
            per_plan.append({"row": key, "fort": os.path.basename(path)[:-len("_plan.json")], **row})
    print()
    _print(table)
    print()
    for key, t in table.items():
        if t["_names"]:
            names = ", ".join(f"{n} x{c}" for n, c in sorted(t["_names"].items(), key=lambda kv: (-kv[1], kv[0])))
            print(f"{key}: {names}")
    if a.json:
        with open(a.json, "w", encoding="utf-8") as f:
            json.dump(per_plan, f, indent=1)
    bad = sum(t["after"] for t in table.values())
    turned = sum(t["after_turned"] for t in table.values())
    upper = sum(t["after_upper"] for t in table.values())
    print(f"\n{'OK' if not bad else 'FAIL'}: {bad} roofed rooms above grade still stand in no block "
          f"unmeant ({turned} turned and {upper} upper-storey-only rooms left unhoused by design)")
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
