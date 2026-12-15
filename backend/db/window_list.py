"""window_list.py — THE ONE WINDOW LIST a plan keep's two views draw (Phase W).

The user, 2026-11-21: "Windows don't always match either, and often the
external view looks like it has a whole additional floor with windows and
stuff which doesn't exist in the interior view." The outside drew the plan's
windows AND the facade fill, culled by its own 3-D tests, spaced and grouped
by its own passes; the storey views drew the plan's list as compute_windows
gave it. Now the backend decides ONCE (logs/unify/PLAN_W.md, REVIEW 1
DECISIONS RW1-RW10) and both tiers draw what they are served:

- the plan's windows the outside can show (keep_dims.served_windows, snapped
  to a face within WINDOW_SNAP where none was nearer, RW7), each put on its
  block's body face as settlementBuildings keepMassing put it and culled by
  ITS tests, ported here exactly (constants named as there): over its
  block's body top (HEAD_CLEAR), inside another block's body, parapet or roof
  or the curtain (buried3d: occAt, curtainAt over wallRuns), its dressed
  stone within STONE_CLEAR / DRUM_STONE_CLEAR of another block (stoneClash),
  in the keep's doorway or a gate's arch (inOpening). A window whose room has
  no block (an oriel, a gallery: keep_dims `unhoused`) stays, drawn inside
  only (`interior_only`); one whose housed room has no face near is dropped
  from BOTH views (`dropped`, with why);
- the facade fill (keep_dims.facade_windows), through the same tests: a
  fill light is `blind` — exterior only, never a row of the storey views
  (RW3) — unless a room's wall stands right behind it (FW3, _backing): then
  it is that room's window, cut on that wall inside. The plan windows the
  outside cannot show are culled BEFORE the fill is laid (precull, FW2), so
  the fill lights the face where one was;
- spaced ONCE (castleWindows fitWindowSpacing, facade_audit's mirror): the
  plan's against the plan's, a group never against itself; the fill among
  them, the plan's left as they fit alone (RW8) — the fitted `w` is served;
- grouped ONCE (castleWindows groupPiece's extents and keepMassing drawnOf's
  end test): a group whose members do not all stand falls into its runs of
  consecutive members on one face; a run under two, or one whose piece will
  not stand clear, is ungrouped (RW4). Each surviving group carries its
  `group_room` (how far along its face its stone may reach, from its first
  member), so both tiers lay the same piece.

Each record keeps every field the clients read and adds `id` ('p<i>' the
plan list's i-th window, 'f<j>' the fill's j-th — stable across serves of one
plan), `seq` (that i or j: the rolls and shades keyed on it), `blind`,
`snapped`, `interior_only`, `rx`, `ry` (the room-edge point the storey views
cut it at; None when blind). Pure in the plan, the served massing and the
style; no conn.
"""
from __future__ import annotations

import math

from db import castle_windows as cw
from db.facade_audit import FACE_N, Block, face_len, face_point, fit_window_spacing

# ---- MIRROR game/src/render/settlementBuildings.ts keepMassing ----------------
HEAD_CLEAR = 0.25         # place(): fy + head > bodyTop(b) - 0.25
BURY_OUT = 0.3            # buried3d: tested this far proud of the face
STONE_CLEAR = 0.15        # stoneClash
DRUM_STONE_CLEAR = 0.7
DOOR_CLEAR = 2.2          # inOpening: within this of the keep door...
DOOR_CLEAR_Y = 3.8        # ...with its foot under this
ARCH_MARGIN = 0.3         # ...or in a gate's arch, this margin round it
DOOR_MARGIN = 1.6         # snapToRect's margin on a non-gate block
KEEP_TOWER_FACETED = True  # tower_form unsaid (settlementBuildings KEEP_TOWER_FACETED)
# ---- MIRROR game/src/render/castleWindows.ts groupPiece / arcadePiece ---------
GROUP_ROUND = "arcade"
ARCADE_GAP, ARCADE_BLIND_MIN = 0.03, 0.35
GROUP_FRAME_B, GROUP_SIDE, GROUP_TOP_GAP = 0.22, 0.06, 0.14
GROUP_LABEL_OV, GROUP_LABEL_H = 0.12, 0.15
SINGLE_LIGHTS = ("slit", "square")


def style_of(style):
    """(window_arch, tower_faceted, group_round) of a castle_style dict, as
    the settlement tier reads them (windowArchOf, towerFaceted, groupRound)."""
    s = style if isinstance(style, dict) else {}
    arch = "pointed" if s.get("window_arch") == "pointed" else "round"
    faceted = s["tower_form"] == "faceted" if s.get("tower_form") else KEEP_TOWER_FACETED
    gr = s.get("group_round") if s.get("group_round") in ("frame", "arcade") else GROUP_ROUND
    return arch, faceted, gr


def _resolve(rec):
    """castleWindows.resolveWindow's numbers: (kind, lights, w, sill, head)."""
    kind = cw.normalize_kind(rec.get("kind"))
    lights = (2 if rec.get("lights") == 2 else 3) if kind == "great" else 2 if kind == "two_light" else 1
    d = cw.SIZE.get(kind) if isinstance(cw.SIZE.get(kind), tuple) else None
    w, sill, head = rec.get("w"), rec.get("sill"), rec.get("head")
    full = all(isinstance(v, (int, float)) for v in (w, sill, head)) and w > 0.05 and head > sill + 0.1
    if not full and d:
        w, sill, head = d
    return kind, lights, float(w), float(sill), float(head)


def _wall_runs(walls):
    """settlementBuildings wallRuns: the curtain's blocks as runs (a, b, T, h)."""
    out, i = [], 0

    def sz(m):
        return m["x2"] - m["x1"], m["y2"] - m["y1"]

    def ctr(m):
        return (m["x1"] + m["x2"]) / 2.0, (m["y1"] + m["y2"]) / 2.0
    while i < len(walls):
        run = [walls[i]]
        while i + len(run) < len(walls):
            prev, nxt = run[-1], walls[i + len(run)]
            (pw, pl), (nw, nl) = sz(prev), sz(nxt)
            (px, pz), (nx, nz) = ctr(prev), ctr(nxt)
            step = math.hypot(nx - px, nz - pz)
            if not (abs(pw - nw) < 0.08 and abs(pl - nl) < 0.08) or step < 0.3 or step > max(pw, pl):
                break
            if len(run) >= 2:
                (ax, az), (bx, bz) = ctr(run[0]), ctr(run[1])
                l0, l1 = math.hypot(bx - ax, bz - az) or 1.0, step or 1.0
                if ((bx - ax) * (nx - px) + (bz - az) * (nz - pz)) / (l0 * l1) < 0.995:
                    break
            run.append(nxt)
        w0, l0 = sz(run[0])
        if len(run) == 1:
            cx, cz = ctr(run[0])
            ln, T = max(w0, l0), min(w0, l0)
            a, b = ((cx - ln / 2, cz), (cx + ln / 2, cz)) if w0 >= l0 else ((cx, cz - ln / 2), (cx, cz + ln / 2))
            out.append((a, b, T, float(run[0]["h"])))
        else:
            c0, cn = ctr(run[0]), ctr(run[-1])
            span = math.hypot(cn[0] - c0[0], cn[1] - c0[1])
            piece = span / (len(run) - 1)
            ux, uz = (cn[0] - c0[0]) / span, (cn[1] - c0[1]) / span
            T = (w0 - piece * abs(ux)) / abs(uz) if abs(uz) > 0.25 else (l0 - piece * abs(uz)) / abs(ux)
            if not (0.8 < T < 4):
                T = 2.0
            out.append(((c0[0] - ux * piece / 2, c0[1] - uz * piece / 2),
                        (cn[0] + ux * piece / 2, cn[1] + uz * piece / 2), T, float(run[0]["h"])))
        i += len(run)
    return out


class _Keep:
    """The served massing as keepMassing draws it, and its window tests."""

    def __init__(self, massing, sty, door):
        self.arch, self.faceted, self.group_round = sty
        self.blocks, si = [], 0
        for i, b in enumerate(massing):
            self.blocks.append(Block(i, b, None if b.get("kind") == "wall" else si))
            si += b.get("kind") != "wall"
        self.solid = [o for o in self.blocks if not o.wall]
        self.runs = _wall_runs([o.b for o in self.blocks if o.wall])
        n = max(1, len(self.solid))
        self.mx = sum(o.cx for o in self.solid) / n
        self.my = sum(o.cy for o in self.solid) / n
        self._door(door)

    # -- the block frames (keepMassing geoOf / inside / faceOpen / gateOut) --
    def _buried_except(self, blk, x, y):
        return any(o is not blk and o.inside(x, y) for o in self.solid)

    def _face_open(self, blk, k, along=0.0):
        return not self._buried_except(blk, *blk.to_plan(*face_point(k, blk.ox, blk.oz, blk.W, blk.L, along, 0.6)))

    def gate_out(self, blk):
        if getattr(blk, "_gate", None) is not None:
            return blk._gate
        opn = [self._face_open(blk, k) for k in range(4)]
        best = next((k ^ 1 for k in range(4) if not opn[k] and opn[k ^ 1]), None)
        if best is None:
            lx, lz = blk.dir_in(blk.cx - self.mx, blk.cy - self.my)
            ln = math.hypot(lx, lz) or 1.0
            score, best = -math.inf, 0
            for k in range(4):
                if any(opn) and not opn[k]:
                    continue
                sc = FACE_N[k][0] * lx / ln + FACE_N[k][1] * lz / ln
                if sc > score:
                    score, best = sc, k
        blk._gate = best
        return best

    def _door(self, dp):
        """The keep door's point on its face and the gate arches (keepMassing)."""
        self.door_p, self.arches = None, {}
        door_blk, door_at, best = None, None, math.inf
        if dp is not None:
            for blk in self.solid:
                if blk.round:
                    continue
                allow = [self.gate_out(blk)] if blk.kind == "gate" else [0, 1, 2, 3]
                margin = max(blk.W, blk.L) if blk.kind == "gate" else DOOR_MARGIN
                px, pz = blk.to_local(*dp)
                dx, dz = px - blk.ox, pz - blk.oz
                for k in range(4):
                    ln = face_len(k, blk.W, blk.L)
                    off = blk.W / 2 if k < 2 else blk.L / 2
                    raw = dz if k < 2 else dx
                    across = dx * FACE_N[k][0] if k < 2 else dz * FACE_N[k][1]
                    lim = max(0.0, ln / 2 - margin)
                    along = max(-lim, min(lim, raw))
                    if k not in allow or not self._face_open(blk, k, along):
                        continue
                    dist = math.hypot(across - off, raw - along) + (2 if across < off - 0.5 else 0)
                    if dist < best:
                        best, door_blk, door_at = dist, blk, (k, along)
            # (PLAN_CT2 C1) a sill on a ROUND block's wall nearer than any open face is that tower's door
            round_door = None
            for blk in self.solid:
                if not blk.round:
                    continue
                b = blk.b
                fac = blk.poly and (int(b["sides"]) < 12 or self.faceted)
                r = float(b["radius"]) if blk.poly else (b["x2"] - b["x1"] + (b["y2"] - b["y1"])) / 4.0
                n = int(b["sides"]) if fac else 0
                wall_r = r * math.cos(math.pi / n) if fac else r
                dist = abs(math.hypot(dp[0] - blk.cx, dp[1] - blk.cy) - wall_r)
                if dist >= min(best, 1.5):
                    continue
                a0 = math.atan2(dp[1] - blk.cy, dp[0] - blk.cx)

                def snap(a):
                    if not fac:
                        return a
                    th0, st = math.radians(float(b.get("rot") or 0.0)) + math.pi / n, 2 * math.pi / n
                    return th0 + math.floor((a - th0) / st + 0.5) * st

                def clear(a):
                    ux, uz = math.cos(a), math.sin(a)
                    return all(not self._buried_except(blk, blk.cx + ux * (wall_r + 0.6) - uz * t,
                                                       blk.cy + uz * (wall_r + 0.6) + ux * t) for t in (-1.5, 0.0, 1.5))
                got = None
                for k in range(13):
                    for s in ((1, -1) if k else (1,)):
                        a = snap(a0 + s * k * 5 * math.pi / 180)
                        if clear(a):
                            got = a
                            break
                    if got is not None:
                        break
                if got is None:
                    continue
                best, door_blk, door_at, round_door = dist, None, None, (blk, got, wall_r)
            if door_blk is not None and door_at is not None:
                k, along = door_at
                self.door_p = door_blk.to_plan(*face_point(k, door_blk.ox, door_blk.oz, door_blk.W - door_blk.inset,
                                                           door_blk.L - door_blk.inset, along))
            if round_door is not None:
                blk, a, wall_r = round_door
                self.door_p = (blk.cx + math.cos(a) * wall_r, blk.cy + math.sin(a) * wall_r)
        for blk in self.solid:
            if blk.kind != "gate" or blk.round:
                continue
            k = self.gate_out(blk)
            W, L = blk.W - blk.inset, blk.L - blk.inset
            along = door_at[1] if (door_blk is blk and door_at and door_at[0] == k) else 0.0
            ax, az = blk.to_plan(*face_point(k, blk.ox, blk.oz, W, L, along))
            nx, nz = blk.dir_plan(*FACE_N[k])
            aw = min(3.4, face_len(k, W, L) * 0.62)
            self.arches[blk.i] = (ax, az, nx, nz, aw / 2, min(blk.h * 0.62, aw / 0.72))

    # -- what stands where (occAt, curtainAt, drumOf, inBody) --
    def drum_of(self, o):
        b = o.b
        if o.poly and int(b["sides"]) >= 12 and not self.faceted:
            return o.cx, o.cy, float(b["radius"])
        if o.cyl:
            return (b["x1"] + b["x2"]) / 2.0, (b["y1"] + b["y2"]) / 2.0, (b["x2"] - b["x1"] + (b["y2"] - b["y1"])) / 4.0
        return None

    def in_body(self, o, x, z):
        d = self.drum_of(o)
        if d:
            return math.hypot(x - d[0], z - d[1]) < d[2]
        if o.round:
            return o.inside(x, z)
        bx, bz = (o.cx, o.cy) if o.turned else (o.ox, o.oz)
        u, v = o.dir_in(x - bx, z - bz)
        return abs(u) < (o.W - o.inset) / 2 and abs(v) < (o.L - o.inset) / 2

    def occ_at(self, o, x, z):
        H, b = o.top, o.b
        if o.round:
            r = float(b["radius"]) if o.poly else min(b["x2"] - b["x1"], b["y2"] - b["y1"]) / 2.0
            d, D = math.hypot(x - o.cx, z - o.cy), 2 * r
            pr = b.get("plan_rect")
            dl = (pr[2] - pr[0] + (pr[3] - pr[1])) / 2.0 if pr else D
            cd = D * 0.62 if dl > 12 else D * 1.02
            ch = D * 0.5 if dl > 12 else D * (0.82 if dl > 8 else 1.12) + 1.0
            top = max(H + 2.07, H + 1.47 + ch * (1 - 2 * d / cd) if d < cd / 2 else -math.inf)
            if self.in_body(o, x, z):
                return 0.0, top
            return (H - 0.2, top) if d < r * 1.16 else None
        W, L = o.W - o.inset, o.L - o.inset
        bx, bz = (o.cx, o.cy) if o.turned else (o.ox, o.oz)
        u, v = o.dir_in(x - bx, z - bz)
        in_outline = o.inside(x, z)
        roof = b.get("roof") or ("gable" if o.kind == "range" else "merlons")
        if roof in ("gable", "hip"):
            along_x = self.gate_out(o) < 2 if o.kind == "gate" else W >= L
            span = L if along_x else W
            tan = math.tan(min(math.radians(46), math.atan(min(6, span * 0.45) / (span / 2))))
            if roof == "hip" and min(W, L) / max(W, L) > 0.8:
                k = max(abs(u) / (W / 2 + 0.45), abs(v) / (L / 2 + 0.45))
                if k > 1:
                    return None
                rise, drop = min(W, L) / 2 * tan, 0.45 * tan
                roof_y = H - drop + (rise + drop) * (1 - k)
            else:
                al, ac = (u, v) if along_x else (v, u)
                if abs(al) > (W if along_x else L) / 2 + 0.3 or abs(ac) > span / 2 + 0.45:
                    return None
                roof_y = H + (span / 2 - abs(ac)) * tan
            return (0.0, roof_y) if in_outline else (roof_y - 0.3, roof_y)
        crown = H + 1.28 if roof == "merlons" else H
        if in_outline:
            return 0.0, crown
        if roof == "merlons" and abs(u) < W / 2 + 0.32 and abs(v) < L / 2 + 0.32:
            return H - 0.64, crown
        return None

    def curtain_at(self, x, z):
        top = -math.inf
        for (ax, az), (bx, bz), T, h in self.runs:
            dx, dz = bx - ax, bz - az
            ln = math.hypot(dx, dz) or 1.0
            t = ((x - ax) * dx + (z - az) * dz) / ln
            d = abs((z - az) * dx - (x - ax) * dz) / ln
            if t < -0.1 or t > ln + 0.1:
                continue
            if d < T / 2 + 0.05:
                top = max(top, h + 1.28)
            elif d < (T + 1.3) / 2:
                top = max(top, 1.6)
        return (0.0, top) if top > -math.inf else None

    # -- the window tests (buried3d, stoneClash, inOpening) --
    def buried3d(self, blk, px, pz, nx, nz, ylo, yhi, half):
        for s in (0, -1, 1):
            qx, qz = px + nx * BURY_OUT - nz * s * half, pz + nz * BURY_OUT + nx * s * half
            for o in self.solid:
                if o is not blk:
                    occ = self.occ_at(o, qx, qz)
                    if occ and occ[1] > ylo and occ[0] < yhi:
                        return True
            c = self.curtain_at(qx, qz)
            if c and c[1] > ylo and c[0] < yhi:
                return True
        return False

    def stone_clash(self, blk, px, pz, nx, nz, ylo, yhi, half):
        on_drum = self.drum_of(blk) is not None
        clear = DRUM_STONE_CLEAR if on_drum else STONE_CLEAR
        outs = (0.02, 0.15, 0.3) if on_drum else (0.15, 0.3)
        ts = [u for t in (0, half * 0.5, half, half + clear * 0.5, half + clear) for u in ((0,) if t == 0 else (t, -t))]

        def hits(sp):
            return sp is not None and sp[1] > ylo and sp[0] < yhi
        for t in ts:
            for out in outs:
                qx, qz = px + nx * out - nz * t, pz + nz * out + nx * t
                if hits(self.curtain_at(qx, qz)) or any(o is not blk and hits(self.occ_at(o, qx, qz)) for o in self.solid):
                    return True
        return False

    def in_opening(self, blk, px, pz, nx, nz, ylo, half):
        if self.door_p and math.hypot(px - self.door_p[0], pz - self.door_p[1]) < DOOR_CLEAR and ylo < DOOR_CLEAR_Y:
            return True
        a = self.arches.get(blk.i)
        return bool(a and nx * a[2] + nz * a[3] > 0.9
                    and abs((px - a[0]) * -a[3] + (pz - a[1]) * a[2]) < a[4] + half + ARCH_MARGIN
                    and ylo < a[5] + ARCH_MARGIN)

    def face_point(self, rec):
        """keepMassing place(): the window's point on its block's BODY face
        (a box's standing half its inset in from the served face; a smooth
        drum's on its circle at the window's bearing) and its normal."""
        blk = self.blocks[rec["block"]]
        nl = math.hypot(rec["nx"], rec["ny"]) or 1.0
        nx, nz = rec["nx"] / nl, rec["ny"] / nl
        d = self.drum_of(blk)
        fx, fz = face_xy(rec)
        if d:
            dl = math.hypot(fx - d[0], fz - d[1]) or 1.0
            nx, nz = (fx - d[0]) / dl, (fz - d[1]) / dl
            return blk, d[0] + nx * d[2], d[1] + nz * d[2], nx, nz
        if rec.get("fnx") is not None:      # (FW1) snapped onto a face turned from it
            nx, nz = rec["fnx"], rec["fny"]
        ins = 0.0 if blk.round else blk.inset / 2
        return blk, fx - nx * ins, fz - nz * ins, nx, nz


def face_xy(rec):
    """A served window's point on its grown face: its room edge `off` out
    along its normal, or the foot a snap found (`ox`, `oy`, FW1)."""
    if rec.get("ox") is not None:
        return rec["ox"], rec["oy"]
    nl = math.hypot(rec["nx"], rec["ny"]) or 1.0
    off = rec.get("off") or 0.0
    return rec["x"] + rec["nx"] / nl * off, rec["y"] + rec["ny"] / nl * off


def _layout(kind, lights, w, sill, head, arch):
    """castleWindows.windowLayout's lights [(x, w, spring)], hood (span,
    spring, band) or None, and top — what groupPiece reads."""
    B = cw.CW_BAND
    if kind == "single":
        k = cw.CW_RISE[arch]
        lw = max(0.2, min(w, (head - sill - cw.CW_MIN_SHAFT) / k))
        spring = head - lw * k
        return [(0.0, lw, spring)], None, spring + cw._EXTRADOS[arch] * lw
    n = 2 if lights == 2 else 3
    per = n + 2 * B * (n - 1)
    rise = cw._HOOD_RISE[arch]
    max_span = (head - sill - cw.CW_MIN_SHAFT) / rise

    def span_of(ww):
        return ww + 2 * B * (ww / per) + 2 * cw.CW_HOOD_GAP
    if span_of(w) > max_span:
        w = (max_span - 2 * cw.CW_HOOD_GAP) / (1 + (2 * B) / per)
    lw, span = w / per, span_of(w)
    hs = head - rise * span
    # (round lights spring with the hood; a pointed castle's stepped lancets
    # stand under it — groupPiece reads only the hood then)
    ls = [(-w / 2 + lw / 2 + i * (lw + 2 * B * lw), lw, max(hs, sill + cw.CW_MIN_SHAFT)) for i in range(n)]
    return ls, (span, hs, cw.CW_HOOD_BAND * span), head + cw._HOOD_CROWN[arch] * span


def group_extent(members, arch, max_top, lo, hi, round_style):
    """castleWindows.groupPiece's (outer0, outer1, bottom, stoneTop) for
    members [(along, (kind, lights, w, sill, head))], or None when the piece
    will not stand under max_top (the caller draws them one by one)."""
    B, HB, GAP = cw.CW_BAND, cw.CW_HOOD_BAND, cw.CW_HOOD_GAP
    ms = []
    for along, (kind, lights, w, sill, head) in sorted(members, key=lambda m: m[0]):
        ls, hood, ltop = _layout(kind, lights, w, sill, head, arch)
        arc, top = None, 0.0
        if hood:
            arc, top = hood, ltop
        elif arch == "round":
            span = ls[0][1] * (1 + 2 * B) + 2 * GAP
            arc, top = (span, ls[0][2], HB * span), ls[0][2] + (0.5 + HB) * span
        half = arc[0] / 2 + arc[2] if arc else max(abs(x) + lw * (0.5 + B) for x, lw, _s in ls)
        if not arc:
            top = max(s + cw._EXTRADOS[arch] * lw for _x, lw, s in ls)
        ms.append((along, ls, half, top, sill))
    sill = min(m[4] for m in ms)
    if arch == "round" and round_style == "arcade":
        lights = sorted((a + x, lw, s) for a, ls, _h, _t, _s in ms for x, lw, s in ls)
        arcs = [(x, lw * (1 + 2 * B) + 2 * ARCADE_GAP, s) for x, lw, s in lights]
        arcs = [(x, sp, s, HB * sp) for x, sp, s in arcs]
        tops = [s + (0.5 + HB) * sp for _x, sp, s, _b in arcs]
        for A, Bq in zip(arcs, arcs[1:]):
            free = (Bq[0] - Bq[1] / 2 - Bq[3]) - (A[0] + A[1] / 2 + A[3])
            if free >= ARCADE_BLIND_MIN:
                unit = (A[1] + 2 * A[3] + Bq[1] + 2 * Bq[3]) / 2
                n = max(1, math.floor(free / unit + 0.5))
                sp = (free / n) / (1 + 2 * HB)
                tops.append(min(A[2], Bq[2]) + (0.5 + HB) * sp)
        stone_top = max(tops)
        if stone_top > max_top + 1e-6:
            return None
        return (min(x - sp / 2 - b for x, sp, _s, b in arcs) - cw.CW_SILL_PAD,
                max(x + sp / 2 + b for x, sp, _s, b in arcs) + cw.CW_SILL_PAD, sill - cw.CW_SILL_H, stone_top)
    label = arch == "pointed"

    def end(room_w):
        pad = GROUP_LABEL_OV if label else cw.CW_SILL_PAD
        if room_w >= GROUP_SIDE + GROUP_FRAME_B + pad:
            return GROUP_SIDE, GROUP_FRAME_B, pad
        side = min(GROUP_SIDE, max(0.01, room_w * 0.2))
        band = min(GROUP_FRAME_B, room_w - side)
        return side, (band if band >= 0.06 else 0.0), 0.0
    s0 = min(m[0] - m[2] for m in ms)
    s1 = max(m[0] + m[2] for m in ms)
    eL, eR = end(s0 - lo), end(hi - s1)
    stone_max = max(m[3] for m in ms)
    head_h = GROUP_LABEL_H if label else GROUP_FRAME_B
    gap = GROUP_TOP_GAP
    if stone_max + gap + head_h > max_top:
        gap = max(0.03, max_top - stone_max - head_h)
    if stone_max + gap + head_h > max_top + 1e-6:
        return None
    return (s0 - eL[0] - eL[1] - eL[2], s1 + eR[0] + eR[1] + eR[2], sill - cw.CW_SILL_H,
            stone_max + gap + head_h)


def door_of(plan, massing, door=None):
    """The keep door in the plan frame: `door` when the caller resolved it
    (FW8: a town or estate castle's chosen keep door, town_castle
    lay_grounds), else the plan's entrance walked out through the shell."""
    if door is not None:
        return float(door[0]), float(door[1])
    ent = plan.get("entrance") or {}
    if "x" not in ent or "y" not in ent:
        return None
    try:
        from db.castle_grounds import keep_exterior_door
        got = keep_exterior_door((float(ent["x"]), float(ent["y"])), massing)
    except Exception:
        got = None
    return got if got is not None else (float(ent["x"]), float(ent["y"]))


def _cull(K, r, arch, stone=False):
    """keepMassing place()'s tests of one window at its width: why it cannot
    stand outside ('head', 'buried', 'opening'; with `stone` only the stone
    clash, at its fitted width) or None."""
    blk, px, pz, nx, nz = K.face_point(r)
    kind, lights, w, sill, head = _resolve(r)
    half, top = cw.window_stone_arch(kind, w, sill, head, lights, arch)
    fy = r.get("fy") or 0.0
    if stone:
        return "stone" if K.stone_clash(blk, px, pz, nx, nz, fy + sill - 0.1, fy + top, half) else None
    if fy + head > blk.top - HEAD_CLEAR:
        return "head"
    if K.buried3d(blk, px, pz, nx, nz, fy + sill, fy + head, w / 2):
        return "buried"
    if K.in_opening(blk, px, pz, nx, nz, fy + sill, half - cw.CW_SILL_PAD):
        return "opening"
    return None


def _min_w(r):
    """How narrow a window may be drawn to clear its stone: MIN_OPENING (a
    slit 60% of itself; never wider than it is) — of its width BEFORE any
    spacing narrowed it (G6: `_w0`, never a slit's 60% of 60%)."""
    w = float(r.get("_w0") or r["w"])
    return 0.6 * w if cw.normalize_kind(r.get("kind")) == "slit" else min(w, cw.MIN_OPENING)


def precull(plan, sh, served, sty, door=None):
    """(FW2) (the keep's _Keep, `served` with every plan window the outside
    cannot show — over its block's head, buried, in the door — made faceless:
    `off` None, `cull` why), run BEFORE the facade fill reads which windows
    are faceless, so the fill lights the face where one was culled (a snapped
    one included) instead of leaving it blank. Fresh dicts where changed."""
    massing, info = sh
    if info is None:
        return None, served
    K = _Keep(massing, sty, door_of(plan, massing, door))
    out = []
    for r in served:
        if r.get("off") is not None and r.get("block") is not None and not K.blocks[r["block"]].wall:
            why = _cull(K, r, sty[0])
            if why == "head":
                # (THE BAR) its head brought under the wall head where the
                # light still opens MIN_OPENING: the same window, both views
                _k, _l, _w, sill, _h = _resolve(r)
                head = round(K.blocks[r["block"]].top - HEAD_CLEAR - (r.get("fy") or 0.0) - 0.005, 3)
                if head - sill >= cw.MIN_OPENING:
                    low = {**r, "head": head}
                    why = _cull(K, low, sty[0])
                    if why is None:
                        r = low
            if why is None and _cull(K, {**r, "w": _min_w(r)}, sty[0], stone=True):
                why = "stone"       # (even at its narrowest: the fill may light that face instead)
            if why is not None:
                r = {**r, "off": None, "cull": why}
        out.append(r)
    return K, out


# (FW3) a fill light stands on a room's wall when that wall is within its
# face's growth and this much more behind it (InteriorTier cuts a window on a
# wall within 0.45 m of its row), on a wall turned at most RAY_MIN_DOT from it.
BACK_REACH = 0.45
BACK_WHYS = ("void", "shape", "no_face")


def _backing(rec, massing, by_z, taken):
    """(FW3) (room key, rx, ry, wall dir, wall normal) of the roofed room
    whose wall a fill light's inward ray meets first, within its face's
    growth + BACK_REACH — or None: blind (no room wall behind it, an open
    court first, G2: a room that takes no windows, a wall too short for it
    clear of its corners, or a window of that room already there: `taken`
    {(room, z): [(x, y, w)]}, the storey views' windows)."""
    from shapely.geometry import LineString, Point
    from db.keep_dims import RAY_MIN_DOT
    if rec.get("fill_why") not in BACK_WHYS or rec.get("block") is None:
        return None
    g = massing[rec["block"]].get("grow") or [0.0]
    face = rec.get("face")
    grow = g[face] if len(g) == 4 and isinstance(face, int) and 0 <= face < 4 else max(g)
    nl = math.hypot(rec["nx"], rec["ny"]) or 1.0
    nx, ny = rec["nx"] / nl, rec["ny"] / nl
    x, y = rec["x"] + nx * 0.02, rec["y"] + ny * 0.02
    reach = max(0.0, grow) + BACK_REACH + 0.02
    ray = LineString([(x, y), (x - nx * reach, y - ny * reach)])
    best = None
    for key, s, roofed in by_z.get(rec["z"], ()):
        if s.contains(Point(x, y)):
            return None             # the face point inside a room: not a wall it stands on
        hit = ray.intersection(s.exterior)
        if hit.is_empty:
            continue
        pts = [hit] if hit.geom_type == "Point" else [g2 for g2 in getattr(hit, "geoms", []) if g2.geom_type == "Point"]
        for p in pts:
            d = math.hypot(p.x - x, p.y - y)
            if best is None or d < best[0]:
                best = (d, key, s, roofed, p.x, p.y)
    if best is None or not best[3]:     # (roofed and taking windows: cw.room_rule)
        return None
    _d, key, s, _roofed, hx, hy = best
    cs = list(s.exterior.coords)
    sign = 1.0 if s.exterior.is_ccw else -1.0
    half = float(rec["w"]) / 2.0
    clear = max(cw.CORNER_CLEAR, half + cw.JAMB_MIN)
    for (ax, ay), (bx, by) in zip(cs, cs[1:]):
        ln = math.hypot(bx - ax, by - ay)
        if ln < 1e-6:
            continue
        ux, uy = (bx - ax) / ln, (by - ay) / ln
        t = (hx - ax) * ux + (hy - ay) * uy
        if abs((hx - ax) * -uy + (hy - ay) * ux) > 1e-4 or not -1e-4 <= t <= ln + 1e-4:
            continue
        wnx, wny = sign * uy, -sign * ux
        # (G2) a miss on this wall (turned from the light, its corner too
        # near, a window of the room already in that stretch) tries the next
        if wnx * nx + wny * ny < RAY_MIN_DOT or t < clear or t > ln - clear:
            continue
        if any(abs((ox - ax) * -uy + (oy - ay) * ux) < 0.1
               and abs((ox - ax) * ux + (oy - ay) * uy - t) < half + ow / 2.0 + cw.JAMB_MIN
               for ox, oy, ow in taken.get((key, rec["z"]), ())):
            continue
        return key, hx, hy, (ux, uy), (wnx, wny)
    return None


def window_list(plan, sh, served, fill, wins, sty, K=None):
    """(the one list, its non-blind windows as compute_windows dicts for the
    storey views' rows, what was dropped [{id, why}]) — see the module
    docstring. `served` is keep_dims.served_windows' list (index for index
    with `wins`, compute_windows'; precull's, its culled windows faceless
    with their `cull`), `fill` facade_windows', `sty` style_of, `K` precull's
    _Keep (built here when not given)."""
    massing, info = sh
    arch, _faceted, round_style = sty
    recs = []
    for i, w in enumerate(served):
        recs.append({**w, "id": f"p{i}", "seq": i, "fill": False, "blind": False, "_w0": w["w"],
                     "snapped": bool(w.get("snapped")), "interior_only": False, "rx": w["x"], "ry": w["y"]})
    for j, w in enumerate(fill):
        recs.append({**w, "id": f"f{j}", "seq": j, "fill": True, "blind": True, "snapped": False, "_w0": w["w"],
                     "interior_only": False, "rx": None, "ry": None})
    dropped = []
    if info is None:
        for r in recs:
            r.pop("_w0", None)
        rows = [{**wins[r["seq"]], "id": r["id"]} for r in recs if not r["fill"]]
        return recs, rows, dropped
    if K is None:
        K = _Keep(massing, sty, door_of(plan, massing))

    # CULLED FIRST (FW5): what the outside cannot show (no face, over the
    # head, buried, in the door; an oriel's, drawn inside only) never narrows
    # what it can. A plan window's reason was found by precull.
    for r in recs:
        why = r.pop("cull", None)
        if why == "stone" and not r["fill"]:
            # (THE BAR) it opens on the air, only its dressing would meet the
            # neighbour: kept INSIDE, the outside's fill lighting that face
            r.update(interior_only=True, outside_why="stone")
            continue
        if why == "deep" and not r["fill"]:
            # (orchestrator 11-21) its room stands metres inside a massing deeper
            # than the storey's rooms: kept INSIDE as today (inner stairs and
            # passages must not go dark); the massing depth is Phase S's question
            r.update(interior_only=True, outside_why="deep")
            continue
        if why is None and (r.get("off") is None or r.get("block") is None or K.blocks[r["block"]].wall):
            if not r["fill"] and info["room_block"].get(r.get("room")) is None:
                r["interior_only"] = True       # an oriel's, a gallery's: no block, drawn inside only
                continue
            why = "no_face"
        if why is None and r["fill"]:
            why = _cull(K, r, arch)
        r["_drop"] = why

    # SPACED ONCE (RW8): the plan's among themselves, then the fill among them all.
    def item(r):
        # (G4) at the point and normal it is DRAWN at (a drum's radial one)
        kind, lights, w, sill, head = _resolve(r)
        _blk, px, pz, fnx, fny = K.face_point(r)
        return (px, pz, fnx, fny, r.get("fy") or 0.0,
                {"kind": kind, "w": w, "sill": sill, "head": head, "lights": lights}, r.get("group"))
    plan_recs = [r for r in recs if not r["fill"] and not r["interior_only"] and r["_drop"] is None]
    fill_recs = [r for r in recs if r["fill"] and r["_drop"] is None]
    for r, w in zip(plan_recs, fit_window_spacing([item(r) for r in plan_recs], arch)):
        r["w"] = round(w, 4)
    if fill_recs:
        pitems = [item(r) for r in plan_recs]
        got = fit_window_spacing(pitems + [item(r) for r in fill_recs], arch)[len(plan_recs):]
        for r, w in zip(fill_recs, got):
            w0 = r["w"]
            r["w"] = w
            # ...and clear of each plan window as it STANDS (fixed: the
            # combined pass shared the gap between the two)
            it = item(r)
            k, lt, _w, sill, head = _resolve(r)
            for p in pitems:
                if math.hypot(p[0] - it[0], p[1] - it[1]) > 6.0:
                    continue
                ph, ptop = cw.window_stone_arch(p[5]["kind"], p[5]["w"], p[5]["sill"], p[5]["head"], p[5]["lights"], arch)
                if p[4] + ptop <= it[4] + sill - cw.CW_SILL_H or it[4] + cw.window_stone_arch(k, w, sill, head, lt, arch)[1] \
                        <= p[4] + p[5]["sill"] - cw.CW_SILL_H:
                    continue
                pr = cw.stone_rect(p[0], p[1], p[2], p[3], ph)

                def meets(ww):
                    return cw._rects_meet(pr, cw.stone_rect(it[0], it[1], it[2], it[3],
                                                            cw.window_stone_arch(k, ww, sill, head, lt, arch)[0]))
                if meets(w):
                    lo, hi = 0.0, w
                    for _ in range(18):
                        mid = (lo + hi) / 2
                        lo, hi = (lo, mid) if meets(mid) else (mid, hi)
                    w = lo
            # (RW8) a fill light narrowed under MIN_OPENING (a slit: under
            # 60% of itself) is a sliver: dropped, never drawn
            if w < w0 - 1e-6 and w < (0.6 * w0 if k == "slit" else cw.MIN_OPENING):
                r["_drop"] = "narrow"
            r["w"] = round(w, 4)

    # STONE at the served widths (keepMassing place()'s last test), then PLACED.
    placed = []
    for r in recs:
        why = r.pop("_drop", None)
        if r["interior_only"]:
            placed.append((r, None))
            continue
        if why is None and _cull(K, r, arch, stone=True):
            # (THE BAR) its stone too near another block: narrowed until it
            # clears (to MIN_OPENING; a slit to 60% of itself) — else a room's
            # window stays INSIDE (it opens on the air; only its dressing
            # would meet the neighbour), the fill's goes
            w0 = r["w"]
            lo = min(w0, _min_w(r))
            if not _cull(K, {**r, "w": lo}, arch, stone=True):
                hi = w0
                for _ in range(12):
                    mid = (lo + hi) / 2
                    lo, hi = (lo, mid) if _cull(K, {**r, "w": mid}, arch, stone=True) else (mid, hi)
                r["w"] = round(lo, 4)
            elif not r["fill"]:
                r["interior_only"] = True
                r["outside_why"] = "stone"
                placed.append((r, None))
                continue
            else:
                why = "stone"
        if why is not None:
            dropped.append({"id": r["id"], "why": why, "fill": r["fill"]})
            continue
        blk, px, pz, nx, nz = K.face_point(r)
        kind, lights, w, sill, head = _resolve(r)
        half = cw.window_stone_arch(kind, w, sill, head, lights, arch)[0]
        placed.append((r, (blk, px, pz, nx, nz, r.get("fy") or 0.0, (kind, lights, w, sill, head), half)))

    # GROUPED ONCE (RW4; keepMassing drawnOf): runs of consecutive members on one face.
    def same_face(a, b):
        return (a[0] is b[0] and abs(a[5] - b[5]) < 0.05 and a[3] * b[3] + a[4] * b[4] > 0.995
                and abs((b[1] - a[1]) * a[3] + (b[2] - a[2]) * a[4]) < 0.06)

    def t_of(p):
        return p[1] * p[4] - p[2] * p[3]
    units, by_group = [], {}
    for r, p in placed:
        if p is None:
            continue
        g = r.get("group")
        if g and (r.get("group_n") or 0) > 1 and p[6][0] not in SINGLE_LIGHTS:
            if (r["fill"], g) not in by_group:
                by_group[(r["fill"], g)] = []
                units.append(by_group[(r["fill"], g)])
            by_group[(r["fill"], g)].append((r, p))
        else:
            units.append((r, p))
    flat = []
    for u in units:
        if not isinstance(u, list):
            flat.append(u)
            continue
        u.sort(key=lambda m: m[0].get("group_i") or 0)
        run = []
        for m in u:
            if run and not (same_face(run[-1][1], m[1]) and (m[0].get("group_i") or 0) == (run[-1][0].get("group_i") or 0) + 1):
                flat.append(run if len(run) > 1 else run[0])
                run = []
            run.append(m)
        flat.append(run if len(run) > 1 else run[0])

    def span(u):
        ms = u if isinstance(u, list) else [u]
        return min(t_of(p) - p[7] for _r, p in ms), max(t_of(p) + p[7] for _r, p in ms)
    spans = [span(u) for u in flat]
    for ui, u in enumerate(flat):
        if not isinstance(u, list):
            u[0].update(group=None, group_i=0, group_n=1, group_room=None)
            continue
        o = u[0][1]
        t0 = t_of(o)
        a0, a1 = spans[ui]
        lo, hi = -math.inf, math.inf
        for vi, v in enumerate(flat):
            q = (v[0] if isinstance(v, list) else v)[1]
            if vi == ui or not same_face(o, q):
                continue
            b0, b1 = spans[vi]
            if b1 <= a0 + 0.01:
                lo = max(lo, (b1 + a0) / 2)
            elif b0 >= a1 - 0.01:
                hi = min(hi, (a1 + b0) / 2)
        rlo, rhi = lo - t0 + 0.01, hi - t0 - 0.01
        G = group_extent([(t_of(p) - t0, p[6]) for _r, p in u], arch, o[0].top - HEAD_CLEAR - o[5], rlo, rhi,
                         round_style)

        def clear(G):
            for t in (G[0], G[1]):
                ex, ez = o[1] + o[4] * t, o[2] - o[3] * t
                if (K.buried3d(o[0], ex, ez, o[3], o[4], o[5] + G[2], o[5] + G[3], 0)
                        or K.stone_clash(o[0], ex, ez, o[3], o[4], o[5] + G[2], o[5] + G[3], 0)
                        or K.in_opening(o[0], ex, ez, o[3], o[4], o[5] + G[2], 0)):
                    return False
            return True
        if G is not None and clear(G):
            gid = u[0][0]["group"] + ("" if len(u) == u[0][0]["group_n"] else f"#{u[0][0].get('group_i') or 0}")
            room = [None if math.isinf(rlo) else round(rlo, 4), None if math.isinf(rhi) else round(rhi, 4)]
            for k, (r, _p) in enumerate(u):
                r.update(group=gid, group_i=k, group_n=len(u), group_room=room)
        else:
            for r, _p in u:
                r.update(group=None, group_i=0, group_n=1, group_room=None)
    out = []
    for r, p in placed:
        if p is None:
            r.update(group=None, group_i=0, group_n=1, group_room=None)
        out.append(r)
    # (FW5) a group that fell apart spaces its members as singles now (fitting
    # only narrows: their stone clears more, never less)
    # — never under its MIN_OPENING (G6): one whose stone would still meet a
    # neighbour's there is kept INSIDE ('stone'), the one at a time
    drawn = [r for r, p in placed if p is not None and not r["fill"]]
    while drawn:
        got = fit_window_spacing([item(r) for r in drawn], arch)
        low = next((i for i, (r, w) in enumerate(zip(drawn, got))
                    if not r.get("group") and w < min(r["w"], _min_w(r)) - 1e-6), None)
        if low is None:
            for r, w in zip(drawn, got):
                r["w"] = round(min(r["w"], w), 4)
            break
        drawn.pop(low).update(interior_only=True, outside_why="stone")

    # (FW3) a fill light with a room's wall behind it is that ROOM's window:
    # cut in the storey views on that wall, lit by that room's schedule.
    by_z = {}
    from db.castle_grammar.geometry import shape_of
    from db.keep_dims import OPEN_KINDS, WALK_KINDS, _room_kind, light_windows
    for rm in plan.get("rooms") or []:
        if _room_kind(rm) in WALK_KINDS:
            continue
        try:
            by_z.setdefault(rm.get("z", 0), []).append((rm.get("key"), shape_of(rm), _room_kind(rm) not in OPEN_KINDS
                                                        and cw.room_rule(rm) is not None))
        except Exception:
            continue
    glaze = {}
    for w in wins:
        glaze.setdefault(w["room"], w.get("glazing_class"))
    # (G2) the room windows the storey views cut already (inside-only ones too)
    taken = {}
    for r in out:
        r.pop("_w0", None)
        if not r["fill"]:
            taken.setdefault((r["room"], r["z"]), []).append((r["rx"], r["ry"], float(r["w"])))
    backed = {}
    for r in out:
        if not r["fill"]:
            continue
        got = _backing(r, massing, by_z, taken)
        if got is None:
            continue
        key, hx, hy, (ux, uy), (wnx, wny) = got
        taken.setdefault((key, r["z"]), []).append((hx, hy, float(r["w"])))
        gc = r["glazing_class"] if r.get("kind") == "slit" else (glaze.get(key) or r["glazing_class"])
        r.update(blind=False, room=key, rx=round(hx, 3), ry=round(hy, 3), glazing_class=gc,
                 glazing=cw.resolve_glazing(gc))
        light_windows(plan, [r])
        backed[r["id"]] = (hx, hy, ux, uy, wnx, wny)
    rows = []
    for r in out:
        if r["blind"]:
            continue
        if r["fill"]:
            hx, hy, ux, uy, wnx, wny = backed[r["id"]]
            src = {"room": r["room"], "z": r["z"], "x": hx, "y": hy, "ux": ux, "uy": uy, "nx": wnx, "ny": wny,
                   "kind": r["kind"], "lights": 1, "sill": r["sill"], "head": r["head"], "transom": False,
                   "glazing_class": r["glazing_class"], "wall_class": r.get("cls"),
                   "quad": [] if abs(ux) < 0.999 and abs(uy) < 0.999 else None}
        else:
            src = dict(wins[r["seq"]])
        # the storey views cut the FITTED width (RW8): the row's quad too
        rect, quad = cw._quad(src["x"], src["y"], src["ux"], src["uy"], src["nx"], src["ny"], r["w"],
                              src.get("quad") is not None)
        src.update(id=r["id"], w=r["w"], head=r["head"], rect=rect, quad=quad)
        rows.append(src)
    return out, rows, dropped
