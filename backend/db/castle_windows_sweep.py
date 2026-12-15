"""castle_windows_sweep.py — do a keep's windows read as medieval, and line up?

NOT a probe (run_probes never picks it up): no world, no conn, no Kuzu. Like
castle_shell_sweep it solves plans in memory — every archetype of every tier,
forced, for N fake rosters each — and optionally reads a world's cached plans
(plain JSON, read-only), and measures db/castle_windows.compute_windows:

    kinds    windows per kind (slit, square, single, two_light, great); `high`
             the high lights of rooms whose every bay was blocked; `tower`
             those placed by the tower rule (off the facade grid)
    slits    why: `s_field` a walled plan's field side (curtain realism),
             `s_low` an outer wall at grade or below, `s_room` stairs and
             garderobes
    align    `v_elig` windows with a room above or below whose wall on the same
             facade line can take a window at that bay; `v_align` of those, the
             ones with a window in that very bay (share printed); `v_off`
             windows of adjacent storeys, on one line, that overlap along it
             without lining up (want 0)
    clear    `in_door` windows inside a door's clear radius on their storey
             (high lights excepted — they stand over the keep-clear), `over_door`
             any opening over a door's opening, `close` two windows of one
             storey and line closer than their run's bay pitch, `pier` two
             openings closer than MIN_PIER (all want 0)
    rooms    `hall_bad` a great hall's windows that are neither great, a slit
             nor a high light; `chapel_bad` a chapel's lights not stained;
             `hall_none` halls with no great window; `chapel_end` chapels with
             a great end window, `chapel_side` with it on a side wall (no end
             could take one); `chapel_none` chapels with no window at all
    heights  `head_bad` heads over their storey's clamp, `sill_bad` grade sills
             under GRADE_SILL (want 0)
    dark     rooms that want windows and have a window wall, but got none
             (the kinds most often dark are listed under the table)
    furn     (R6) windows left out behind a piece of furniture against their
             wall (castle_windows.piece_behind; by piece under the table), and
             `furnhi` the high lights raised over a piece in their place (or
             put on a room the furniture left dark)
    corner   lights left out because their stone met a window's on the
             massing views' grown faces at a corner (castle_windows._corners)
    groups   (R5, a tag) `groups` groups tagged, `g_win` windows in them,
             `g2`/`g3`/`g4` groups of 2, 3, 4 (GROUP_MAX); by room and kind
             under the table
    fill     (keep_dims.facade_windows, through serve_keep's one list: the
             `fill` windows the outside draws) the facade fill:
             `fill` lights, of them `f_above` above the rooms' deck, `f_void`
             on a stretch no room stands behind, `f_shape` where the room
             behind has no wall along the face, `f_nof` where its window has
             no face, `f_norm` on a block with no rooms; `f_slit` slits

Also pins the numbers castle_windows mirrors against their TS sources
(castleDress COURSE / SURROUND / BATTER, settlementBuildings' eaves and corbel
courses and gate arch, InteriorTier's wall heads), prints castle_style's
window_arch share per rank, and with --dump dumps one plan's windows per
facade per storey (bay index, kind, w, sill, head).

Run from backend/ with the MAIN checkout's venv:

    ../backend/.venv/Scripts/python.exe -m db.castle_windows_sweep --n 20
        [--seed0 0] [--world <name, world dir or tier3 dir>] [--only h_plan,palace]
        [--dump <fort id prefix>]
"""
from __future__ import annotations

import argparse
import contextlib
import glob
import io
import json
import math
import os
import re
import sys
from collections import Counter

if __package__ in (None, ""):  # script mode
    sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from db import castle_windows as cw  # noqa: E402

HERE = os.path.dirname(os.path.abspath(__file__))
GAME_SRC = os.path.join(HERE, "..", "..", "game", "src")
ALIGN_TOL = 0.05


def parity():
    """[(name, ok, detail)] — the mirrored constants against their sources."""
    out = []

    def read(rel):
        with open(os.path.join(GAME_SRC, rel), "r", encoding="utf-8") as f:
            return f.read()
    try:
        cd = read(os.path.join("render", "castleDress.ts"))
        m = re.search(r"export const COURSE = \{ h: ([0-9.]+),", cd)
        out.append(("castleDress COURSE.h is castle_windows.COURSE_H",
                    bool(m) and float(m.group(1)) == cw.COURSE_H, m.group(0) if m else "not found"))
        m = re.search(r"export const SURROUND = \{ band: ([0-9.]+),", cd)
        out.append(("castleDress SURROUND.band is castle_windows.SURROUND_BAND",
                    bool(m) and float(m.group(1)) == cw.SURROUND_BAND, m.group(0) if m else "not found"))
        m = re.search(r"export const BATTER = \{[^}]*rise: ([0-9.]+),", cd)
        out.append(("castleDress BATTER.rise is castle_windows.BATTER_RISE (grade sills clear it)",
                    bool(m) and float(m.group(1)) == cw.BATTER_RISE, m.group(0) if m else "not found"))
        sb = read(os.path.join("render", "settlementBuildings.ts"))
        m = re.search(r"lay\(ox, ground \+ bodyH - ([0-9.]+), oz, W \+ 0\.32, ([0-9.]+), L \+ 0\.32,", sb)
        drop = float(m.group(1)) + float(m.group(2)) / 2 if m else None
        out.append(("settlementBuildings' eaves course reaches TOP_COURSE_DROP under the top",
                    drop is not None and drop <= cw.TOP_COURSE_DROP + 1e-9, f"{drop}"))
        m = re.search(r"lay\(lcx, yTop - ([0-9.]+), lcz, W \+ pad, ([0-9.]+), L \+ pad,", sb)
        drop = float(m.group(1)) + float(m.group(2)) / 2 if m else None
        out.append(("settlementBuildings' corbel courses reach no lower than TOP_COURSE_DROP",
                    drop is not None and drop <= cw.TOP_COURSE_DROP + 1e-9, f"{drop}"))
        m = re.search(r"const aw = Math\.min\(([0-9.]+), faceLen\(k, W, L\) \* 0\.62\);\s*"
                      r"const ah = Math\.min\(bodyH \* 0\.62, aw / ([0-9.]+)\);", sb)
        ok = bool(m) and abs(float(m.group(1)) / 2 - cw.GATE_ARCH_HALF) < 1e-9 \
            and abs(float(m.group(1)) / float(m.group(2)) + 0.45 - cw.PORTAL_TOP) < 1e-9
        out.append(("the gate arch (keepBlock) is GATE_ARCH_HALF wide and under PORTAL_TOP", ok,
                    m.group(0) if m else "not found"))
        # keep_dims.facade_windows mirrors servedWindows' keep-door clear, the
        # upper storeys' ladder (upperLines) and the gate arch
        from db import keep_dims as kd
        # (Phase W: the outside's occlusion tests are the backend's now —
        # db/window_list.py inOpening — so the fill's clear is pinned to it)
        from db import window_list as wl
        out.append(("window_list's keep-door clear is keep_dims FILL_DOOR_CLEAR / FILL_DOOR_CLEAR_Y",
                    wl.DOOR_CLEAR == kd.FILL_DOOR_CLEAR and wl.DOOR_CLEAR_Y == kd.FILL_DOOR_CLEAR_Y,
                    f"{wl.DOOR_CLEAR} / {wl.DOOR_CLEAR_Y}"))
        out.append(("castle_windows.GROWN_OUT is keep_dims' OUTER_FACE / COURT_FACE (the grown faces)",
                    cw.GROWN_OUT == {"outer": kd.OUTER_FACE, "court": kd.COURT_FACE}, str(cw.GROWN_OUT)))
        m = re.search(r"for \(let y = b\.deck; y < bodyH - ([0-9.]+); y \+= storeyH\)", sb)
        m2 = re.search(r"const storeyH = ([0-9.]+);", sb)
        out.append(("upperLines' ladder is keep_dims FILL_LADDER / FILL_LADDER_TOP",
                    bool(m) and bool(m2) and float(m.group(1)) == kd.FILL_LADDER_TOP
                    and float(m2.group(1)) == kd.FILL_LADDER, m.group(0) if m else "not found"))
        m = re.search(r"const aw = Math\.min\(([0-9.]+), faceLen\(k, W, L\) \* ([0-9.]+)\);\s*"
                      r"const ah = Math\.min\(bodyH \* ([0-9.]+), aw / ([0-9.]+)\);", sb)
        out.append(("the gate arch (keepBlock) is keep_dims FILL_GATE_ARCH_*",
                    bool(m) and float(m.group(1)) == kd.FILL_GATE_ARCH_W
                    and float(m.group(2)) == kd.FILL_GATE_ARCH_SHARE == float(m.group(3))
                    and float(m.group(4)) == kd.FILL_GATE_ARCH_RATIO, m.group(0) if m else "not found"))
        cwt = read(os.path.join("render", "castleWindows.ts"))

        def cnum(name):
            m = re.search(rf"const {name} = ([0-9.]+);", cwt)
            return float(m.group(1)) if m else None
        m = re.search(r"export const LIGHT_BAND = \{ front: ([0-9.]+), chamfer: ([0-9.]+) \}", cwt)
        got = {"BAND": float(m.group(1)) + float(m.group(2)) if m else None,
               "HOOD_BAND": cnum("HOOD_BAND"), "HOOD_R_POINTED": cnum("HOOD_R_POINTED"),
               "MIN_SHAFT": cnum("MIN_SHAFT"), "HOOD_GAP": cnum("HOOD_GAP"), "SILL_PAD": cnum("SILL_PAD"),
               "SLIT_JAMB": cnum("SLIT_JAMB"), "LINTEL_H": cnum("LINTEL_H"), "SILL_H": cnum("SILL_H"),
               "SILL_OUT": cnum("SILL_OUT"), "EMBED": cnum("EMBED"), "GAP_BETWEEN": cnum("GAP_BETWEEN")}
        want = {"BAND": cw.CW_BAND, "HOOD_BAND": cw.CW_HOOD_BAND, "HOOD_R_POINTED": cw.CW_HOOD_R_POINTED,
                "MIN_SHAFT": cw.CW_MIN_SHAFT, "HOOD_GAP": cw.CW_HOOD_GAP, "SILL_PAD": cw.CW_SILL_PAD,
                "SLIT_JAMB": cw.CW_SLIT_JAMB, "LINTEL_H": cw.CW_LINTEL_H, "SILL_H": cw.CW_SILL_H,
                "SILL_OUT": cw.CW_SILL_OUT, "EMBED": cw.CW_EMBED, "GAP_BETWEEN": cw.STONE_GAP}
        bad = {k: (got[k], v) for k, v in want.items() if got[k] is None or abs(got[k] - v) > 1e-9}
        out.append(("castleWindows.ts stone numbers are castle_windows' (CW_*, STONE_GAP)", not bad, str(bad)))
        forms = ("const half = kind === 'slit' ? w / 2 + SLIT_JAMB + 0.03 : w * (0.5 + BAND) + 0.03;",
                 "out.outer = lw * (0.5 + BAND);",
                 "const spanOf = (ww: number) => ww + 2 * BAND * (ww / per) + 2 * HOOD_GAP;",
                 "out.outer = span / 2 + hoodBand;",
                 "export const stoneHalfWidth = (L: WindowLayout): number => L.outer + SILL_PAD;",
                 "const RISE: Record<WindowArch, number> = { round: 0.5, pointed: Math.sqrt(3) / 2 };")
        missing = [f for f in forms if f not in cwt]
        out.append(("castleWindows.ts windowLayout's stone formulas are window_stone's", not missing,
                    str(missing)))
        # R5: the client reads the group TAGS; where it mirrors the numbers
        # they must be these
        got = {"GROUP_GAP": cnum("GROUP_GAP"), "GROUP_MAX": cnum("GROUP_MAX")}
        bad = {k: (v, getattr(cw, k)) for k, v in got.items() if v is not None and abs(v - getattr(cw, k)) > 1e-9}
        out.append(("castleWindows.ts GROUP_GAP / GROUP_MAX, where mirrored, are castle_windows' ("
                    + (", ".join(k for k, v in got.items() if v is not None) or "not mirrored: the client reads the tags")
                    + ")", not bad, str(bad)))
        it = read(os.path.join("tiers", "InteriorTier.ts"))

        def num(name):
            m = re.search(rf"const {name} = ([0-9.]+);", it)
            return float(m.group(1)) if m else None
        out.append(("InteriorTier WALL_HEIGHT / TALL_WALL are castle_windows'",
                    (num("WALL_HEIGHT"), num("TALL_WALL")) == (cw.WALL_HEIGHT, cw.TALL_WALL),
                    str((num("WALL_HEIGHT"), num("TALL_WALL")))))
    except OSError as exc:
        out.append(("the TS sources are readable", False, str(exc)))
    out.append(("NORMAL_HEAD_MAX is the wall head less half a course, a surround band and the gap (2.65)",
                abs(cw.NORMAL_HEAD_MAX - 2.65) < 1e-9, str(cw.NORMAL_HEAD_MAX)))
    out.append(("TALL_HEAD_MAX 4.5, GRADE_SILL 0.95, TOP_CLEAR >= 0.4",
                abs(cw.TALL_HEAD_MAX - 4.5) < 1e-9 and abs(cw.GRADE_SILL - 0.95) < 1e-9 and cw.TOP_CLEAR >= 0.4,
                f"{cw.TALL_HEAD_MAX} {cw.GRADE_SILL} {cw.TOP_CLEAR}"))
    return out


COLS = ("plans", "windows", "slit", "square", "single", "two_light", "great", "high", "tower",
        "s_field", "s_low", "s_room", "stained", "v_elig", "v_align", "v_off",
        "in_door", "over_door", "close", "pier", "stone", "down", "hall_bad", "chapel_bad", "hall_none", "chapel_end",
        "chapel_side", "chapel_none", "chapels", "head_bad", "sill_bad", "dark", "rooms_lit",
        "furn", "furn_hi", "corner", "groups", "g_win", "g2", "g3", "g4",
        "fill", "f_above", "f_void", "f_shape", "f_noface", "f_norm", "f_slit")
# the detail tables under the main one: Counters summed over every plan
DETAIL = {"dark_kind": Counter(), "furn_piece": Counter(), "group_room": Counter()}


def _line_key(nx, ny):
    return (round(nx, 3) + 0.0, round(ny, 3) + 0.0)


def measure(plan):
    from db import keep_dims as kd
    from db.castle_grammar import doors as _doors

    wp = cw.window_pass(plan)
    wins = wp["windows"]
    ps = wp["pass"]
    edges = ps.edges_
    rooms = plan["rooms"]
    row = {c: 0 for c in COLS}
    row["plans"] = 1
    row["windows"] = len(wins)
    # R6: the furniture
    row["furn"] = len(ps.furniture_dropped)
    DETAIL["furn_piece"].update(f"{nm} ({rooms[w['room_index']].get('kind')})" for w, nm in ps.furniture_dropped)
    row["furn_hi"] = sum(1 for w in wins if w.get("furniture_high"))
    # the grown faces' corners (castle_windows._corners): lights added since
    # that gave way to a window beside them on the outside
    row["corner"] = len(getattr(ps, "corner_dropped", ()))
    # R5: the groups (tag_groups' tags on the list)
    groups = {}
    for w in wins:
        if w.get("group"):
            groups.setdefault(w["group"], []).append(w)
    row["groups"] = len(groups)
    row["g_win"] = sum(len(g) for g in groups.values())
    for g in groups.values():
        row[f"g{min(len(g), 4)}"] += 1
        kinds = "/".join(sorted({w["kind"] for w in g}))
        DETAIL["group_room"][f"{rooms[g[0]['room_index']].get('kind')} ({kinds}) x{len(g)}"] += 1
    # the facade fill (serve_keep, the call world_api makes)
    if plan.get("massing"):
        sv = kd.serve_keep(plan)
        for f in [w for w in (sv or {}).get("windows") or [] if w.get("fill")]:    # (Phase W: the one list)
            row["fill"] += 1
            row[{"above": "f_above", "void": "f_void", "shape": "f_shape", "no_face": "f_noface",
                 "no_rooms": "f_norm"}[f["fill_why"]]] += 1
            row["f_slit"] += f["kind"] == "slit"
    for w in wins:
        row[w["kind"]] += 1
        row["high"] += bool(w.get("high"))
        row["tower"] += bool(w.get("tower"))
        row["stained"] += w["glazing_class"] == "stained"
        if w["kind"] == "slit":
            if w.get("curtain") == "field":
                row["s_field"] += 1
            elif (rooms[w["room_index"]].get("kind") or "") in cw.SLIT_ROOMS:
                row["s_room"] += 1
            else:
                row["s_low"] += 1

    # the facade lines, geometrically: (normal, offset) -> windows / edges by z
    def dks(nx, ny, x, y):
        return nx * x + ny * y, -ny * x + nx * y
    by_line = {}
    for w in wins:
        if w.get("tower"):
            continue
        d, s = dks(w["nx"], w["ny"], w["x"], w["y"])
        by_line.setdefault(_line_key(w["nx"], w["ny"]), []).append((d, s, w))
    edge_by = {}
    for e in edges:
        if cw.room_rule(rooms[e["ri"]]) is None:
            continue
        edge_by.setdefault(_line_key(e["nx"], e["ny"]), []).append(e)
    for key, ws in by_line.items():
        for d, s, w in ws:
            for dz in (-1, 1):
                z2 = w["z"] + dz
                room_there = any(e["z"] == z2 and abs(e["d"] - d) <= cw.LINE_TOL
                                 and e["s0"] + cw.CORNER_CLEAR - 1e-6 <= s <= e["s1"] - cw.CORNER_CLEAR + 1e-6
                                 for e in edge_by.get(key, ()))
                others = [(s2, w2) for d2, s2, w2 in ws if w2["z"] == z2 and abs(d2 - d) <= cw.LINE_TOL]
                if room_there:
                    row["v_elig"] += 1
                    if any(abs(s2 - s) < ALIGN_TOL for s2, _w2 in others):
                        row["v_align"] += 1
                if dz == 1:
                    row["v_off"] += sum(1 for s2, w2 in others
                                        if ALIGN_TOL <= abs(s2 - s) < (w["w"] + w2["w"]) / 2)
        # one storey: spacing
        per = {}
        for d, s, w in ws:
            per.setdefault((w["z"], round(d / cw.LINE_TOL)), []).append((s, w))
        for g in per.values():
            g.sort(key=lambda t: t[0])
            for (s1, w1), (s2, w2) in zip(g, g[1:]):
                if s2 - s1 < (w1["w"] + w2["w"]) / 2 + cw.MIN_PIER - 1e-6:
                    row["pier"] += 1
                if w1.get("line") == w2.get("line") and w1.get("run") == w2.get("run") \
                        and s2 - s1 < w1["pitch"] - ALIGN_TOL:
                    row["close"] += 1

    # stone: no two windows' dressed stone meets (castleWindows' own test)
    row["down"] = sum(1 for w in wins if w.get("downgraded"))
    for i, a in enumerate(wins):
        for b in wins[i + 1:]:
            if cw.stone_meets(a, b, ps.level_y):
                row["stone"] += 1

    # doors, by storey
    room_z = {r["key"]: r["z"] for r in rooms}
    doors_z = {}
    for dd in plan.get("doors") or []:
        for zz in {room_z.get(dd.get("a")), room_z.get(dd.get("b"))} - {None}:
            doors_z.setdefault(zz, []).append((dd["x"], dd["y"], dd.get("kind") or "normal"))
    ent = plan.get("entrance") or {}
    if "x" in ent:
        doors_z.setdefault(room_z.get(ent.get("room"), 0), []).append((ent["x"], ent["y"], ent.get("kind", "portal")))
    for w in wins:
        for dx, dy, kind in doors_z.get(w["z"], ()):
            dist = math.hypot(w["x"] - dx, w["y"] - dy)
            if dist < _doors.half_w(kind) + w["w"] / 2:
                row["over_door"] += 1
            if not w.get("high") and dist < _doors.clear_r(kind) - 1e-6:
                row["in_door"] += 1

    # rooms
    lit = Counter(w["room_index"] for w in wins)
    has_edge = {e["ri"] for e in edges}
    for ri, r in enumerate(rooms):
        k = r.get("kind") or ""
        mine = [w for w in wins if w["room_index"] == ri]
        if k in cw.GREAT_ROOMS:
            row["hall_bad"] += sum(1 for w in mine if w["kind"] not in ("great", "slit") and not w.get("high")
                                   and not w.get("downgraded"))
            row["hall_none"] += bool(mine) and not any(w["kind"] == "great" for w in mine)
        if k in cw.CHAPEL_ROOMS:
            row["chapels"] += 1
            row["chapel_bad"] += sum(1 for w in mine if w["kind"] != "slit" and w["glazing_class"] != "stained")
            row["chapel_end"] += any(w.get("chapel_great") == "end" for w in mine)
            row["chapel_side"] += any(w.get("chapel_great") == "side" for w in mine)
            row["chapel_none"] += not mine
        if ri in has_edge and cw.room_rule(r) is not None:
            if lit[ri]:
                row["rooms_lit"] += 1
            else:
                row["dark"] += 1
                DETAIL["dark_kind"][k or "?"] += 1
    # heights
    for w in wins:
        r = rooms[w["room_index"]]
        st = ps.storey(r)
        if w["head"] > st["head_max"] + 1e-6:
            row["head_bad"] += 1
        if st["grade"] and w["sill"] < cw.GRADE_SILL - 1e-6:
            row["sill_bad"] += 1
    return row, wins


def _add(tot, row):
    for c in COLS:
        tot[c] += row[c]


def dump(plan, wins, out=print):
    """One plan's windows per facade (line and run) per storey: bay, kind,
    w, sill, head."""
    rooms = plan["rooms"]
    faces = {}
    for w in wins:
        if w.get("tower"):
            key = ("tower", w["room"])
        else:
            key = ("line", w["line"], w["run"])
        faces.setdefault(key, []).append(w)
    for key in sorted(faces, key=lambda k: (k[0], str(k[1:]))):
        ws = faces[key]
        w0 = ws[0]
        bearing = math.degrees(math.atan2(w0["ny"], w0["nx"])) % 360
        if key[0] == "line":
            d = w0["nx"] * w0["x"] + w0["ny"] * w0["y"]
            out(f"FACE line {key[1]} run {key[2]}: normal {bearing:5.1f} deg, offset {d:7.2f} m")
        else:
            out(f"TOWER room {key[1]} ({rooms[w0['room_index']].get('kind')})")
        for z in sorted({w["z"] for w in ws}, reverse=True):
            cells = []
            for w in sorted((w for w in ws if w["z"] == z), key=lambda w: w.get("s", 0.0)):
                tag = f"b{w['bay']}" if w.get("bay") is not None else "facet"
                extra = "*hi" if w.get("high") else ("+T" if w["transom"] else "")
                cells.append(f"{tag}:{w['kind']}/{w['w']:.2f}/{w['sill']:.2f}-{w['head']:.2f}"
                             f"{extra}[{rooms[w['room_index']].get('kind')}]")
            out(f"   z{z}: " + "  ".join(cells))


def arch_share(n=4000):
    """castle_style's window_arch: the share pointed, per rank and wealth
    (resolve_style over synthetic facts), and for a count-heavy mix."""
    from db import castle_style as cs
    base = {"county": "c", "duchy": "d", "kingdom": "k", "elevation": 0.4, "sea_px": None,
            "mountain": False, "river": True, "border": False}
    poor = {**base, "river": False, "mountain": True}
    rows = []
    for rank in (1, 2, 3, 4, 5):
        for label, facts, rich in (("middling", base, False), ("rich", base, True), ("poor", poor, False)):
            p = sum(cs.resolve_style(f"loc_sweep_{rank}_{i}", facts, rank, rich)["window_arch"] == "pointed"
                    for i in range(n)) / n
            rows.append((rank, label, p))
    return rows


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--n", type=int, default=20)
    ap.add_argument("--seed0", type=int, default=0)
    ap.add_argument("--world", default=None)
    ap.add_argument("--only", default=None, help="comma list of archetype names")
    ap.add_argument("--dump", default=None, help="a fort id prefix: dump its windows per facade")
    ap.add_argument("--no-solve", action="store_true", help="only the world's cached plans")
    a = ap.parse_args(argv)

    bad = 0
    for name, ok, detail in parity():
        print(("PASS " if ok else "FAIL ") + name + ("" if ok else f" — {detail}"))
        bad += not ok
    only = set(a.only.split(",")) if a.only else None
    plans = []
    if not a.no_solve:
        from db.castle_grammar import assemble
        from db.keep_dims_sweep import solve_forced
        from db.test_castle_plan import fake_manifest
        for tier in sorted(assemble.REGISTRY):
            for name, _w, fn in assemble.archetypes_for(tier):
                if only and name not in only:
                    continue
                for k in range(a.n):
                    seed = a.seed0 + k
                    with contextlib.redirect_stdout(io.StringIO()):
                        p = solve_forced(tier, fn, f"sweep_{tier}_{name}_{seed}", fake_manifest(tier, seed))
                    if p is not None:
                        plans.append((f"T{tier} {name}", p))
    if a.world:
        from db.castle_grammar.sketch import resolve_plan_dir
        for path in sorted(glob.glob(os.path.join(resolve_plan_dir(a.world), "*_plan.json"))):
            with open(path, "r", encoding="utf-8") as f:
                p = json.load(f)
            p.setdefault("fort_id", os.path.basename(path)[:-len("_plan.json")])
            plans.append((f"world {os.path.basename(path)[:12]} {p.get('archetype')}", p))
    table = {}
    dumped = None
    for key, p in plans:
        with contextlib.redirect_stdout(io.StringIO()):
            row, wins = measure(p)
        _add(table.setdefault(key, {c: 0 for c in COLS}), row)
        if a.dump and str(p.get("fort_id", "")).startswith(a.dump) and dumped is None:
            dumped = (p, wins)
    short = {"two_light": "two_l", "chapel_bad": "ch_bad", "chapel_end": "ch_end", "hall_none": "h_none",
             "chapel_none": "ch_0", "chapel_side": "ch_side",
             "over_door": "o_door", "rooms_lit": "lit", "head_bad": "h_bad", "sill_bad": "s_bad",
             "f_noface": "f_nof", "furn_hi": "furnhi"}
    w = max((len(k) for k in table), default=10) + 2
    cols = [c for c in COLS]
    print("".ljust(w) + " ".join(short.get(c, c).rjust(6) for c in cols) + "  align%")
    tot = {c: 0 for c in COLS}
    for k, t in table.items():
        share = 100.0 * t["v_align"] / t["v_elig"] if t["v_elig"] else 0.0
        print(k.ljust(w) + " ".join(str(t[c]).rjust(6) for c in cols) + f"  {share:5.1f}")
        _add(tot, t)
    share = 100.0 * tot["v_align"] / tot["v_elig"] if tot["v_elig"] else 0.0
    print("ALL".ljust(w) + " ".join(str(tot[c]).rjust(6) for c in cols) + f"  {share:5.1f}")
    want0 = ("v_off", "in_door", "over_door", "close", "pier", "stone", "hall_bad", "chapel_bad", "head_bad",
             "sill_bad")
    for c in want0:
        if tot[c]:
            print(f"FAIL {c} = {tot[c]} (want 0)")
            bad += 1
    print(f"\n{tot['windows']} windows over {tot['plans']} plans: "
          + ", ".join(f"{k} {tot[k]} ({100.0 * tot[k] / max(1, tot['windows']):.0f}%)" for k in cw.KINDS)
          + f"; {tot['v_align']}/{tot['v_elig']} ({share:.1f}%) of the windows with a room over or under"
            f" them line up with a window there; {tot['dark']} rooms that want light got none"
            f" ({tot['rooms_lit']} lit); halls without a great window {tot['hall_none']};"
            f" chapels with a great end window {tot['chapel_end']}/{tot['chapels']},"
            f" a great side window {tot['chapel_side']}, no window {tot['chapel_none']}")
    print(f"\nR5 groups: {tot['groups']} holding {tot['g_win']} windows (of 2: {tot['g2']}, 3: {tot['g3']}, "
          f"{cw.GROUP_MAX}: {tot['g4']}); by room (kinds) x size:")
    for k, v in DETAIL["group_room"].most_common(14):
        print(f"  {v:5d}  {k}")
    print(f"R6 furniture: {tot['furn']} windows left out behind a piece ({tot['furn_hi']} high lights raised over "
          "a piece in their place, or put on a room so darkened); by piece (room):")
    for k, v in DETAIL["furn_piece"].most_common(14):
        print(f"  {v:5d}  {k}")
    print(f"facade fill: {tot['fill']} lights (above the deck {tot['f_above']}, void {tot['f_void']}, shape "
          f"{tot['f_shape']}, no face {tot['f_noface']}, roomless blocks {tot['f_norm']}; slits {tot['f_slit']})")
    print("dark rooms (want light, have a window wall, got none) by kind: "
          + ", ".join(f"{k} {v}" for k, v in DETAIL["dark_kind"].most_common(12)))
    print("\nwindow_arch share pointed (castle_style.resolve_style, 4000 fort ids each):")
    for rank, label, p in arch_share():
        print(f"  rank {rank} {label:8s} {100.0 * p:5.1f}%")
    if dumped is not None:
        p, wins = dumped
        print(f"\n=== {p.get('fort_id')} ({p.get('archetype')}) — windows per facade per storey "
              "(bay:kind/w/sill-head[room]; +T transom, *hi high light) ===")
        dump(p, wins)
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
