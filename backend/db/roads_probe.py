"""
roads_probe.py — headless probe for Finances II D4: banditry, a thief of the
county's wealth (db/finance_roads.py).

Run via run_probes.py --probe roads_probe (a pristine world copy; the live world
is never touched). The county blob under test is written by the probe and put back.

Sections:
  A. pure arithmetic — the baseline formula and its clamps, the drain multiplier,
     the combined floor, the robbery odds (travel_events' real numbers)
  B. the weekly step — seeded value preserved, reversion toward the baseline,
     unrest and robbery bumps (robbery capped), the -5 win, clamps, the 40-crossing
     tidings, replay of the same week a no-op, the next week applies
  C. levers and asks — patrol/walls lower the baseline; the marshal's standing ask
  D. the monthly step and the book
"""
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))
os.environ.setdefault("SOVEREIGN_NO_LLM", "1")

import kuzu  # noqa: E402
from db import world_paths  # noqa: E402
from db import finance_roads as fr  # noqa: E402

PASS = 0
FAIL = 0
TID = "title_roads_probe"


def check(label, ok, detail=""):
    global PASS, FAIL
    if ok:
        PASS += 1
        print(f"  ok    {label}")
    else:
        FAIL += 1
        print(f"  FAIL  {label}  {detail}")


def approx(a, b, tol):
    return abs(a - b) <= tol


# ---------------------------------------------------------------------------
# A. pure arithmetic
# ---------------------------------------------------------------------------

def section_a():
    print("\nA. pure arithmetic")
    blob = {"wealth_mult": 1.0, "corruption": 20}
    check("baseline = 30*1.0 + 0.6*20 = 42", fr.baseline(blob, 0, 0, 0) == 42)
    check("military strength thins it (-120/12)", fr.baseline(blob, 120, 0, 0) == 32)
    check("patrol -4 a man, walls -5 a level", fr.baseline(blob, 0, 2, 1) == 42 - 8 - 5)
    check("baseline floors at 0", fr.baseline(blob, 5000, 3, 3) == 0)
    rich = {"wealth_mult": 3.0, "corruption": 60}
    check("baseline caps at 100", fr.baseline(rich, 0, 0, 0) == 100)
    check("the seed formula agrees at no patrol/walls",
          fr.baseline({"wealth_mult": 1.4, "corruption": 33}, 240, 0, 0)
          == int(max(0, min(100, round(30 * 1.4 + 33 * 0.6 - 240 / 12.0)))))
    check("a bare blob does not raise", fr.baseline({}, 0, 0, 0) == 30)

    check("banditry_of reads the blob", fr.banditry_of({"banditry": 61}) == 61)
    check("banditry_of defaults to the neutral 30", fr.banditry_of({}) == 30)
    check("banditry_of clamps", fr.banditry_of({"banditry": 400}) == 100)

    check("mult at 0 is 1.0", fr.banditry_mult(0) == 1.0)
    check("mult at 50 is 0.75 (-25%)", approx(fr.banditry_mult(50), 0.75, 1e-9))
    check("mult at 100 is 0.5", approx(fr.banditry_mult(100), 0.5, 1e-9))
    check("toll mult is identical", all(fr.toll_mult(b) == fr.banditry_mult(b)
                                        for b in (0, 13, 50, 99, 100)))

    # The combined floor: unrest and banditry together never take more than half.
    drain = None
    try:
        from db import finance_policy as fp
        drain = fp.combined_drain
    except Exception:
        drain = None
    f = drain or (lambda a, b: max(0.5, a * b))
    src = "finance_policy.combined_drain" if drain else "local max(0.5, a*b)"
    check(f"combined floor holds: 0.5 unrest x 0.75 banditry -> 0.5 [{src}]",
          approx(f(0.5, fr.banditry_mult(50)), 0.5, 1e-9))
    check("combined: 0.9 unrest x 0.75 banditry is the plain product",
          approx(f(0.9, fr.banditry_mult(50)), 0.675, 1e-9))
    check("module combined() agrees with the floor",
          approx(fr.combined(0.5, 0.5), 0.5, 1e-9)
          and approx(fr.combined(0.9, 0.75), 0.675, 1e-9))
    check("worst case (unrest x0.5, banditry 100) still leaves half",
          fr.combined(0.5, fr.banditry_mult(100)) == 0.5)

    # Robbery odds: EVENT_BASE_P/100 x the bandits' share of the type mix, by road.
    p50 = fr.robbery_p(50, "local", False)
    p100 = fr.robbery_p(100, "local", False)
    print(f"        robbery_p local: b=50 -> {p50:.4f}, b=100 -> {p100:.4f}")
    check("robbery_p ~0.06-0.08 at banditry 50 on a local road",
          0.055 <= p50 <= 0.085, f"{p50}")
    check("robbery_p ~0.10-0.13 at banditry 100 on a local road",
          0.095 <= p100 <= 0.13, f"{p100}")
    check("escort halves it", approx(fr.robbery_p(50, "local", True), p50 / 2, 1e-12))
    check("rises with banditry", fr.robbery_p(0, "local", False) < p50 < p100)
    check("kings < local < offroad",
          fr.robbery_p(50, "kings", False) < p50 < fr.robbery_p(50, "offroad", False))
    check("unknown road kind falls back to no modifier",
          fr.robbery_p(50, "nonsense", False) == fr.robbery_p(50, "kings", False))
    check("bandit weight matches travel_events' tilt at 40 (22*1.3)",
          fr.bandit_weight(40) == int(22 * 1.3))


# ---------------------------------------------------------------------------
# B. the weekly step
# ---------------------------------------------------------------------------

def _rows(conn, q, p=None):
    res = conn.execute(q, p or {})
    out = []
    while res.has_next():
        out.append(res.get_next())
    return out


def _db_blob(conn, cid):
    return json.loads(_rows(conn, "MATCH (l:LocationNode {id: $id}) RETURN l.blob",
                            {"id": cid})[0][0] or "{}")


def _set_blob(conn, cid, blob):
    conn.execute("MATCH (l:LocationNode {id: $id}) SET l.blob = $b",
                 {"id": cid, "b": json.dumps(blob)})


def _case(conn, cid, blob, state=None, day_ord=700, ms=0, extra=None):
    """Write `blob`, run one weekly step, return (out, state, db_blob)."""
    _set_blob(conn, cid, dict(blob))
    state = state if state is not None else {}
    ctx = {"day_ord": day_ord, "county_ids": [cid],
           "county_blobs": {cid: dict(blob)}}
    if ms is not None:
        ctx["military_strength"] = ms
    ctx.update(extra or {})
    out = fr.week_step(conn, state, {"id": TID, "tier": "Count"}, ctx)
    return out, state, _db_blob(conn, cid), ctx


BASE = {"wealth_mult": 1.0, "corruption": 20}     # baseline 42 at military 0


def section_b(conn, cid):
    print("\nB. the weekly step")
    out, st, db, _ = _case(conn, cid, {**BASE, "banditry": 50}, ms=None)
    check("seeded value preserved when no military strength is supplied",
          db["banditry"] == 50 and "banditry_wk" not in db, f"{db}")
    check("no strength -> no write, no tiding, no charge",
          out["tidings"] == [] and out["gold_delta"] == 0 and out["stmts"] == []
          and out["lines"] == [])

    out, st, db, _ = _case(conn, cid, {**BASE, "banditry": 50})
    check("reverts 5% toward the baseline (50 -> 49.6)",
          approx(db["banditry_x"], 49.6, 1e-9) and db["banditry"] == 50, f"{db}")
    check("the week is stamped in the blob and the cursor",
          db["banditry_wk"] == 100 and st["roads_week"][cid] == 100)
    check("trend recorded as falling", st["roads_trend"][cid] == -1)
    check("the flags carry the level", out["flags"]["banditry"][cid] == 50)

    # Run it forward: a long walk converges on the baseline, never past it.
    blob = {**BASE, "banditry": 90}
    st = {}
    for w in range(100, 260):
        _, st, db, _ = _case(conn, cid, db if w > 100 else blob, state=st,
                             day_ord=w * 7)
    check("160 quiet weeks settle on the baseline (42)",
          41 <= db["banditry"] <= 43, f"{db}")

    out, st, db, _ = _case(conn, cid, {**BASE, "banditry": 50},
                           state={"unrest": {TID: 60}})
    check("unrest >= 50 adds +2 (49.6 + 2)", approx(db["banditry_x"], 51.6, 1e-9), f"{db}")
    out, st, db, _ = _case(conn, cid, {**BASE, "banditry": 50},
                           state={"unrest": {TID: 49}})
    check("unrest 49 adds nothing", approx(db["banditry_x"], 49.6, 1e-9), f"{db}")

    st = {}
    fr.note_robbery(st, cid, 698)
    out, st, db, _ = _case(conn, cid, {**BASE, "banditry": 50}, state=st)
    check("one train robbed adds +1", approx(db["banditry_x"], 50.6, 1e-9), f"{db}")
    st = {}
    for _i in range(5):
        fr.note_robbery(st, cid, 698)
    out, st, db, _ = _case(conn, cid, {**BASE, "banditry": 50}, state=st)
    check("five trains robbed is capped at +2", approx(db["banditry_x"], 51.6, 1e-9), f"{db}")
    check("the weekly counters are cleared", not st["robbed"].get(cid))

    st = {}
    fr.note_ambush_won(st, cid)
    out, st, db, _ = _case(conn, cid, {**BASE, "banditry": 50}, state=st)
    check("an ambush won is -5 (49.6 - 5)", approx(db["banditry_x"], 44.6, 1e-9), f"{db}")
    check("the win counter is cleared", not st["road_wins"].get(cid))

    st = {"unrest": {TID: 90}}
    fr.note_robbery(st, cid, 1)
    fr.note_robbery(st, cid, 1)
    out, st, db, _ = _case(conn, cid, {**BASE, "banditry": 100}, state=st)
    check("clamped at 100", db["banditry"] == 100, f"{db}")
    st = {}
    for _i in range(3):
        fr.note_ambush_won(st, cid)
    out, st, db, _ = _case(conn, cid, {**BASE, "banditry": 2}, state=st)
    check("clamped at 0", db["banditry"] == 0, f"{db}")

    # The 40 crossing.
    st = {}
    fr.note_robbery(st, cid, 1)
    fr.note_robbery(st, cid, 1)
    out, st, db, _ = _case(conn, cid, {**BASE, "banditry": 39}, state=st)
    check("crossing 40 upward tides 'grow lawless'",
          len(out["tidings"]) == 1 and "grow lawless" in out["tidings"][0]
          and out["tidings"][0].startswith("the roads of "), f"{out['tidings']}")
    st = {}
    fr.note_ambush_won(st, cid)
    out, st, db, _ = _case(conn, cid, {**BASE, "banditry": 41}, state=st)
    check("crossing 40 downward tides 'are quieter'",
          len(out["tidings"]) == 1 and "are quieter" in out["tidings"][0],
          f"{out['tidings']}")
    out, st, db, _ = _case(conn, cid, {**BASE, "banditry": 60})
    check("no tiding without a crossing", out["tidings"] == [])

    # Replay: the same week twice is a no-op, counters or not.
    st = {}
    fr.note_robbery(st, cid, 698)
    out, st, db1, ctx = _case(conn, cid, {**BASE, "banditry": 50}, state=st)
    fr.note_robbery(st, cid, 699)           # arrives after the week was struck
    again = fr.week_step(conn, st, {"id": TID, "tier": "Count"},
                         {**ctx, "county_blobs": {cid: dict(db1)}})
    db2 = _db_blob(conn, cid)
    check("replaying the same week changes nothing", db2 == db1 and again["tidings"] == [],
          f"{db1} vs {db2}")
    check("...and clears the stray counter rather than carrying it",
          not st["robbed"].get(cid))
    fresh = {}                              # the state lost (crash), the blob kept
    fr.note_robbery(fresh, cid, 698)
    fr.week_step(conn, fresh, {"id": TID, "tier": "Count"},
                 {**ctx, "county_blobs": {cid: dict(db1)}})
    check("a lost cursor is covered by the blob's own week stamp",
          _db_blob(conn, cid) == db1)
    ctx2 = {**ctx, "day_ord": 707, "county_blobs": {cid: dict(db1)}}
    fr.week_step(conn, st, {"id": TID, "tier": "Count"}, ctx2)
    check("the next week applies", _db_blob(conn, cid)["banditry_wk"] == 101
          and _db_blob(conn, cid)["banditry_x"] != db1["banditry_x"])


# ---------------------------------------------------------------------------
# C. levers and asks
# ---------------------------------------------------------------------------

def section_c(conn, cid):
    print("\nC. levers and the marshal's ask")
    st = {"military": {TID: {"patrol": 2}}}
    _, st, db, _ = _case(conn, cid, {**BASE, "banditry": 50}, state=st)
    check("a patrol of 2 lowers the baseline 42 -> 34 (50 -> 49.2)",
          approx(db["banditry_x"], 49.2, 1e-9), f"{db}")
    st = {"military": {TID: {"patrol": {cid: 1}, "walls": 1}}}
    _, st, db, _ = _case(conn, cid, {**BASE, "banditry": 50}, state=st)
    check("a per-county patrol dict and walls both bite (base 33 -> 49.15)",
          approx(db["banditry_x"], 49.15, 1e-9), f"{db}")
    _, st, db, _ = _case(conn, cid, {**BASE, "banditry": 50}, state={"military": {TID: None}})
    check("a missing military record reads as zero", approx(db["banditry_x"], 49.6, 1e-9))

    title = {"id": TID, "tier": "Count"}

    def ask(b, mil=None):
        state = {"military": {TID: mil or {}}}
        ctx = {"county_ids": [cid], "county_blobs": {cid: {"banditry": b}}}
        return fr.standing_ask(state, title, ctx)

    a = ask(45)
    check("a lawless county with no patrol asks for a patrol road",
          a == {"kind": "patrol_road", "args": {"county_id": cid}, "why": "banditry_high"},
          f"{a}")
    check("under 40 asks nothing", ask(39) is None)
    check("a patrol in place silences the patrol ask", ask(45, {"patrol": 1}) is None)
    a = ask(65, {"patrol": 1})
    check("very lawless, patrolled, no walls -> asks for walls",
          a is not None and a["kind"] == "build_walls" and a["args"] == {"county_id": cid},
          f"{a}")
    check("walls in place silence it", ask(65, {"patrol": 1, "walls": 1}) is None)
    check("patrol is asked before walls", ask(70)["kind"] == "patrol_road")


# ---------------------------------------------------------------------------
# D. the monthly step and the book
# ---------------------------------------------------------------------------

def section_d(conn, cid):
    print("\nD. the monthly step and the book")
    title = {"id": TID, "tier": "Count", "gold": 0, "holder_cid": None}
    blob = {**BASE, "banditry": 50}
    state = {}
    ctx = {"county_ids": [cid], "county_blobs": {cid: blob},
           "coin_render": {cid: 1000}, "day_ord": 700}
    out = fr.month_step(conn, state, title, ctx)
    check("month_step charges nothing and writes nothing",
          out["gold_delta"] == 0 and out["lines"] == [] and out["stmts"] == [])
    check("render_mult at banditry 50 is 0.75", approx(out["flags"]["render_mult"][cid], 0.75, 1e-9))
    check("toll_mult is the same", out["flags"]["toll_mult"][cid] == out["flags"]["render_mult"][cid])
    check("pence lost = 1000 x 0.25 = 250", out["flags"]["lost_pence"][cid] == 250)
    check("the ledger label is 'lost to the roads'", out["flags"]["lost_label"] == "lost to the roads")
    floor = fr.combined(0.5, out["flags"]["render_mult"][cid])
    check("with an unrest x0.5 render the combined floor holds at half", floor == 0.5)

    _set_blob(conn, cid, blob)
    st = {"military": {TID: {"patrol": 1, "walls": 0}}}
    fr.note_robbery(st, cid, 690)
    fr.note_robbery(st, cid, 699)
    fr.note_robbery(st, cid, 600)               # older than a month
    st["roads_trend"] = {cid: 1}
    v = fr.view(conn, st, {**title, "county_ids": [cid]},
                {"day_ord": 700, "county_ids": [cid], "county_blobs": {cid: blob},
                 "military_strength": 0})
    row = v["counties"][0]
    check("view names the county, its level and its baseline",
          row["county_id"] == cid and row["banditry"] == 50 and row["baseline"] == 38,
          f"{row}")
    check("view carries patrol, walls, trend and the month's robberies",
          row["patrol"] == 1 and row["walls"] == 0 and row["trend"] == 1
          and row["robbed_month"] == 2, f"{row}")
    check("view carries the render multiplier", approx(row["render_mult"], 0.75, 1e-9))
    v2 = fr.view(conn, {}, {"id": TID, "county_ids": [cid]})
    check("view works without a ctx (blob read by id, seeded baseline)",
          v2["counties"][0]["banditry"] == 50 and v2["counties"][0]["baseline"] == 50,
          f"{v2}")


def main():
    print("=== roads probe (Finances II D4: banditry) ===")
    section_a()
    db_dir = world_paths.db_file()
    print(f"\nworld: {db_dir}")
    db = kuzu.Database(db_dir)
    conn = kuzu.Connection(db)
    try:
        r = _rows(conn, "MATCH (t:TitleNode {tier: 'Count'})-[:CAPITAL_LOCATION]->"
                        "(c:LocationNode) RETURN c.id, c.blob ORDER BY c.id")
        if not r:
            check("a county exists to test against", False)
        else:
            cid, original = r[0]
            try:
                section_b(conn, cid)
                section_c(conn, cid)
                section_d(conn, cid)
            finally:
                conn.execute("MATCH (l:LocationNode {id: $id}) SET l.blob = $b",
                             {"id": cid, "b": original or ""})
    finally:
        del conn
        db.close()

    from db.probe_harness import assert_single_identity
    assert_single_identity()
    print(f"\n=== {PASS} passed, {FAIL} failed ===")
    sys.exit(0 if FAIL == 0 else 1)


if __name__ == "__main__":
    main()
