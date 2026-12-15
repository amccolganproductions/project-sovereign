"""
finance_roads.py — Finances II, D4: banditry, a thief of the county's wealth.

Doctrine (plans/finances-2-money-means-something.md, D0/D4/D8): `County.blob.banditry`
(0-100) was seeded once at world-gen (population_engine._banditry_level) and never
moved. It is LIVE now. A BASELINE is re-derived from durable facts — the seed formula
with today's values, less the lord's patrol and walls — and the weekly step moves the
live value 5% of the way back toward it (an unanchored walk was the review's worry)
plus events: unrest, trains robbed, ambushes won. It DRAINS the county: coin render and
tolls are multiplied by (1 - banditry/200), under a combined floor shared with unrest
(unrest and banditry together never take more than half the render — the death spiral).
Robbery odds for merchant trains reuse travel_events' real numbers. Pure functions and
small blob writes only: the orchestrator wires `week_step` / `month_step` / `view` and
the caller-side `note_*` hooks (finance_engine, travel_events, justice_engine).

Where the facts live (one store, no schema change):
  * the county's live value, its fractional carry and the week stamp: County.blob
    (`banditry` stays an INT for every existing reader; `banditry_x` is the exact float
    so a 5% pull is not rounded away; `banditry_wk` is the replay guard written in the
    same UPDATE as the value, so a crash cannot apply a week twice);
  * `corruption` and `wealth_mult` are on that same blob (population_engine.py:4457-4461);
  * the weekly counters and cursors are keys of finance_state, filled with setdefault.

ctx keys this module asks the orchestrator for (beyond the standing ones):
  military_strength   int (or {county_id: int}) — the title's TitleNode.military_strength;
                      absent -> the baseline falls back to the county's SEEDED value.
  county_names        optional {county_id: name} for tidings; else one read by id.
"""
import json

from db import travel_events as te

NEUTRAL = 30                 # travel_events treats an unknown county as 30 (:134)
REVERT = 0.05                # the weekly pull toward the baseline
UNREST_BUMP, UNREST_AT = 2, 50
ROBBED_CAP = 2               # +1 per train robbed, capped per county per week
AMBUSH_WON = 5               # -5 per ambush won / outlaw hanged
LAWLESS_AT = 40              # tidings cross here; the marshal asks from here
WALLS_ASK_AT = 60
COMBINED_FLOOR = 0.5         # unrest x banditry never take more than half the render
ROBBED_WINDOW_DAYS = 30      # "robbed this month" in the book: a rolling month

_PATROL_W, _WALLS_W, _CLEARED_HIDEOUT_W = 4, 5, 5


def _clamp(x, lo=0, hi=100):
    return max(lo, min(hi, x))


# ---------------------------------------------------------------------------
# Pure arithmetic
# ---------------------------------------------------------------------------

def baseline(county_blob, military_strength, patrol, walls, conn=None, county_id=None):
    """The level the roads settle toward: the world-gen seed formula
    (population_engine.py:4534-4541: 30*wealth_mult + 0.6*corruption - military/12)
    with today's values, less _PATROL_W * (lance_strength / LANCE_REF) per
    patrolling knight (or flat _PATROL_W per count fallback) and 5 per wall level.
    `wealth_mult` and `corruption` both live on the county blob."""
    blob = county_blob or {}
    wm = float(blob.get("wealth_mult") or 1.0)
    corr = float(blob.get("corruption") or 0)
    if isinstance(patrol, (list, tuple, set, frozenset)):
        cids = [str(c) for c in patrol if c]
        if cids and conn is not None:
            try:
                from db import knights as _kn, manpower as _mp
                lmap = _kn.lance_strength_many(conn, cids)
                patrol_eff = sum(
                    (float(lmap[c]) / _mp.LANCE_REF)
                    if float(lmap.get(c) or 0.0) > 0.0 else 1.0
                    for c in cids
                )
            except Exception:
                patrol_eff = float(len(cids))
        else:
            patrol_eff = float(len(cids))
    else:
        patrol_eff = float(patrol or 0)
    cleared_pen = 0
    if conn is not None and county_id:
        try:
            from db import outlaw_sites as _os_fr
            if _os_fr.has_cleared_hideout(conn, county_id):
                cleared_pen = _CLEARED_HIDEOUT_W
        except Exception:
            pass
    v = (30.0 * wm + 0.6 * corr - (military_strength or 0) / 12.0
         - _PATROL_W * patrol_eff - _WALLS_W * (walls or 0) - cleared_pen)
    return int(_clamp(round(v)))


def banditry_of(county_blob):
    """The live value (the seeded value until the first weekly step moves it)."""
    try:
        return int(_clamp(int((county_blob or {}).get("banditry", NEUTRAL))))
    except (TypeError, ValueError):
        return NEUTRAL


def banditry_mult(b):
    """The share of a county's coin render the roads leave it: 1 - b/200
    (at 50 -> 0.75)."""
    return 1.0 - _clamp(int(b)) / 200.0


def toll_mult(b):
    """Tolls bleed the same way the render does."""
    return banditry_mult(b)


def combined(unrest_mult, banditry_m):
    """Unrest and banditry together never take more than half the render."""
    return max(COMBINED_FLOOR, unrest_mult * banditry_m)


def bandit_weight(b):
    """The bandits' weight in the road-event mix — travel_events.rolled_event
    :133-135, verbatim (the weights are data, not dice)."""
    w = dict(te.TYPE_WEIGHTS)["bandits"]
    return max(4, int(w * (0.3 + _clamp(int(b)) / 40.0)))


def robbery_p(banditry, road_kind, escorted):
    """Chance a merchant train is robbed on one day-leg: the event roll's
    P = EVENT_BASE_P + ROAD_MOD (travel_events :20-21, :122) times the bandits'
    share of the type mix (:133-143), halved when escorted. Unknown road kinds
    carry no modifier (the :122 default)."""
    p = (te.EVENT_BASE_P + te.ROAD_MOD.get(road_kind, 0)) / 100.0
    others = sum(w for n, w in te.TYPE_WEIGHTS if n != "bandits")
    bw = bandit_weight(banditry)
    p *= bw / float(bw + others)
    return p * 0.5 if escorted else p


# ---------------------------------------------------------------------------
# State
# ---------------------------------------------------------------------------

def _ensure(state):
    for k in ("robbed", "road_wins", "roads_week", "roads_seed", "roads_trend",
              "robbed_days"):
        state.setdefault(k, {})
    return state


def note_robbery(state, county_id, day_ord):
    """A merchant train was robbed in this county (called by trade trains)."""
    _ensure(state)
    state["robbed"][county_id] = int(state["robbed"].get(county_id, 0)) + 1
    days = state["robbed_days"].setdefault(county_id, [])
    days.append(int(day_ord))
    del days[:-60]


def note_ambush_won(state, county_id):
    """A stand-and-win on this county's roads, or an outlaw hanged here."""
    _ensure(state)
    state["road_wins"][county_id] = int(state["road_wins"].get(county_id, 0)) + 1


def _patrol_cids_of(mil, county_id):
    """Knight cids patrolling `county_id` from the military book's `patrol_cids`
    (title-wide list or per-county dict), or None when absent."""
    pc = (mil or {}).get("patrol_cids")
    if isinstance(pc, dict):
        pc = pc.get(county_id)
    if isinstance(pc, (list, tuple, set, frozenset)):
        return [str(c) for c in pc if c]
    return None


def _patrol_input(mil, county_id):
    """Prefer patrolling knight cids (`patrol_cids`) when present so `baseline`
    scales by `lance_strength / LANCE_REF`; fall back to the integer count."""
    cids = _patrol_cids_of(mil, county_id)
    if cids:
        return cids
    return _lever(mil, "patrol", county_id)


def _lever(mil, key, county_id):
    """A military lever (patrol / walls) is a title-wide int or a per-county
    dict — read either with a 0 default (finance_military may not exist)."""
    v = (mil or {}).get(key, 0)
    if isinstance(v, dict):
        v = v.get(county_id, 0)
    try:
        n = int(v or 0)
    except (TypeError, ValueError):
        n = 0
    if n == 0 and key == "patrol":
        cids = _patrol_cids_of(mil, county_id)
        if cids:
            return len(cids)
    return n


def _strength(ctx, county_id):
    ms = (ctx or {}).get("military_strength")
    if isinstance(ms, dict):
        ms = ms.get(county_id)
    return None if ms is None else int(ms)


def _live(blob, fallback):
    """The exact live value: the float carry if it still matches the int."""
    b = blob.get("banditry")
    if b is None:
        return float(fallback)
    x = blob.get("banditry_x")
    if x is not None and round(float(x)) == int(b):
        return float(x)
    return float(b)


def _target(state, blob, county_id, ms, mil, conn=None):
    """Baseline for a county, or its seeded value when no strength was given."""
    seed = state["roads_seed"].setdefault(county_id, banditry_of(blob))
    if ms is None:
        return seed
    return baseline(blob, ms, _patrol_input(mil, county_id),
                    _lever(mil, "walls", county_id), conn=conn, county_id=county_id)


def _name(conn, ctx, county_id):
    n = ((ctx or {}).get("county_names") or {}).get(county_id)
    if n:
        return n
    try:
        res = conn.execute("MATCH (l:LocationNode {id: $id}) RETURN l.name",
                           {"id": county_id})
        if res.has_next():
            return res.get_next()[0] or county_id
    except Exception:
        pass
    return county_id


# ---------------------------------------------------------------------------
# The weekly step — the roads drift (blob writes, no coin, no LedgerNode)
# ---------------------------------------------------------------------------

def week_step(conn, state, title, ctx):
    _ensure(state)
    out = {"lines": [], "gold_delta": 0, "stmts": [], "flags": {}, "tidings": []}
    wk = int(ctx.get("day_ord", 0)) // 7      # an absolute week: replay-safe
    unrest = int((state.get("unrest") or {}).get(title["id"], 0))
    mil = (state.get("military") or {}).get(title["id"]) or {}
    levels = out["flags"].setdefault("banditry", {})
    blobs = ctx.get("county_blobs") or {}
    for cid in ctx.get("county_ids") or []:
        blob = blobs.get(cid)
        if not blob:
            continue
        robbed = int(state["robbed"].pop(cid, 0))
        wins = int(state["road_wins"].pop(cid, 0))
        # Guard: the cursor in state, and the stamp the value was written with.
        # Counters are cleared either way — a replayed week must not carry them
        # into the next one.
        if (int(state["roads_week"].get(cid, -1)) >= wk
                or int(blob.get("banditry_wk", -1)) >= wk):
            levels[cid] = banditry_of(blob)
            continue
        base = _target(state, blob, cid, _strength(ctx, cid), mil, conn=conn)
        old = _live(blob, base)
        new = old + REVERT * (base - old)
        if unrest >= UNREST_AT:
            new += UNREST_BUMP
        new += min(ROBBED_CAP, robbed)
        new -= AMBUSH_WON * wins
        new = float(_clamp(round(new, 2)))
        was, now = int(round(old)), int(round(new))
        state["roads_week"][cid] = wk
        state["roads_trend"][cid] = (1 if new > old + 0.05
                                     else -1 if new < old - 0.05 else 0)
        if abs(new - old) > 1e-9:
            blob["banditry"], blob["banditry_x"] = now, round(new, 2)
            blob["banditry_wk"] = wk
            conn.execute("MATCH (l:LocationNode {id: $id}) SET l.blob = $b",
                         {"id": cid, "b": json.dumps(blob)})
            if was < LAWLESS_AT <= now:
                out["tidings"].append(
                    f"the roads of {_name(conn, ctx, cid)} grow lawless")
            elif now < LAWLESS_AT <= was:
                out["tidings"].append(
                    f"the roads of {_name(conn, ctx, cid)} are quieter")
        levels[cid] = now
    return out


# ---------------------------------------------------------------------------
# The monthly step — no charge; the drain is a multiplier on the render
# ---------------------------------------------------------------------------

def month_step(conn, state, title, ctx):
    """Charges nothing. flags: render_mult / toll_mult {county_id: mult} and
    lost_pence {county_id: pence} (coin_render x (1 - mult)); `lost_label` names
    the informational ledger line ("lost to the roads") the orchestrator writes —
    the render is already reduced, so it must NOT be deducted again."""
    _ensure(state)
    mults, tolls_m, lost = {}, {}, {}
    render = ctx.get("coin_render") or {}
    for cid in ctx.get("county_ids") or []:
        blob = (ctx.get("county_blobs") or {}).get(cid)
        if blob is None:
            continue
        m = banditry_mult(banditry_of(blob))
        mults[cid], tolls_m[cid] = m, toll_mult(banditry_of(blob))
        lost[cid] = int(round(int(render.get(cid, 0)) * (1.0 - m)))
    return {"lines": [], "gold_delta": 0, "stmts": [], "tidings": [],
            "flags": {"render_mult": mults, "toll_mult": tolls_m,
                      "lost_pence": lost, "lost_label": "lost to the roads"}}


# ---------------------------------------------------------------------------
# The marshal's ask, and the book
# ---------------------------------------------------------------------------

def standing_ask(state, title, ctx):
    """What the marshal wants done about the roads, or None: a patrol where a
    lawless county (>= 40) has none, else walls where a very lawless one (>= 60)
    has none. Worst county first; ties by id."""
    mil = (state.get("military") or {}).get(title["id"]) or {}
    seen = sorted(((banditry_of(ctx["county_blobs"][c]), c)
                   for c in ctx.get("county_ids") or []
                   if (ctx.get("county_blobs") or {}).get(c)),
                  key=lambda t: (-t[0], t[1]))
    for b, cid in seen:
        if b >= LAWLESS_AT and _lever(mil, "patrol", cid) == 0:
            return {"kind": "patrol_road", "args": {"county_id": cid},
                    "why": "banditry_high"}
    for b, cid in seen:
        if b >= WALLS_ASK_AT and _lever(mil, "walls", cid) == 0:
            return {"kind": "build_walls", "args": {"county_id": cid},
                    "why": "banditry_high"}
    return None


def _counties_of(conn, title, ctx):
    if ctx is not None and "county_ids" in ctx:
        return list(ctx["county_ids"] or [])
    if "county_ids" in title:
        return list(title["county_ids"] or [])
    res = conn.execute(
        "MATCH (t:TitleNode {id: $t})-[:CAPITAL_LOCATION]->(c:LocationNode) "
        "RETURN c.id ORDER BY c.id", {"t": title["id"]})
    return [r[0] for r in _drain(res)]


def _drain(res):
    while res.has_next():
        yield res.get_next()


def view(conn, state, title, ctx=None):
    """What the Economy book shows: per county the live banditry, its baseline,
    the trend of the last weekly step (-1/0/+1), patrol, walls, trains robbed in
    the last 30 days and the share of the render the roads leave."""
    _ensure(state)
    mil = (state.get("military") or {}).get(title["id"]) or {}
    blobs = (ctx or {}).get("county_blobs") or {}
    today = (ctx or {}).get("day_ord")
    rows = []
    for cid in _counties_of(conn, title, ctx):
        blob = blobs.get(cid)
        if blob is None:
            res = conn.execute("MATCH (l:LocationNode {id: $id}) RETURN l.blob",
                               {"id": cid})
            blob = json.loads(res.get_next()[0] or "{}") if res.has_next() else {}
        ms = _strength(ctx, cid)
        if ms is None and title.get("military_strength") is not None:
            ms = int(title["military_strength"])
        b = banditry_of(blob)
        days = state["robbed_days"].get(cid) or []
        ref = int(today) if today is not None else (max(days) if days else 0)
        rows.append({
            "county_id": cid, "name": _name(conn, ctx, cid), "banditry": b,
            "baseline": _target(state, blob, cid, ms, mil, conn=conn),
            "trend": int(state["roads_trend"].get(cid, 0)),
            "patrol": _lever(mil, "patrol", cid), "walls": _lever(mil, "walls", cid),
            "robbed_month": sum(1 for d in days if ref - d < ROBBED_WINDOW_DAYS),
            "render_mult": banditry_mult(b),
        })
    return {"counties": rows}
