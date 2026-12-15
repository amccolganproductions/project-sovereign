"""LAYOUT CACHE probe (first-pulse fix, 2026-11-24; logs/firstpulse/PLAN.md).

A new game's first month froze ~70 s: town_growth drew ~374 town layouts the forge had already drawn
and thrown away. Now the forge keeps them (poi_generator save_layouts) and town_growth draws at most
LAYOUT_DRAW_CAP uncached places a month. This probe, on a world COPY (it stamps places v2 itself):

  E  EQUALITY  a layout the forge path saves (POIGenerator.save_forged_layout) is byte for byte the
               lazy draw's (layout file and heightmap), a coastal Town/City among them when the world has one
  P  PENDING   a fit_rule seat is never saved by the forge gate and never drawn by town_growth
  O  OFF       save_layouts=False (the default) saves nothing; an active county's place is left to
               _materialize_detailed; a charter that differs from kind_for is not cached (kind mismatch)
  C  THE CAP   budget 0 draws nothing; budget 2 over four uncached places draws the first two by id,
               the same two on a second run; month_step takes the cap, and `only=` bypasses it

    backend\\.venv\\Scripts\\python.exe backend\\db\\run_probes.py --probe layout_cache_probe
"""
import datetime
import json
import os
import sys

_HERE = os.path.dirname(os.path.abspath(__file__))
_BACKEND = os.path.dirname(_HERE)
if _BACKEND not in sys.path:
    sys.path.insert(0, _BACKEND)

PASSED, FAILED = [], []


def check(name, cond, detail=""):
    (PASSED if cond else FAILED).append(name)
    print(("PASS " if cond else "FAIL ") + name + (f" - {detail}" if detail and not cond else ""))
    return bool(cond)


if not os.environ.get("SOVEREIGN_WORLD_DIR"):
    print("REFUSING to run: SOVEREIGN_WORLD_DIR unset - use run_probes.py "
          "(the live world must never be opened by a probe).")
    sys.exit(2)
os.environ.setdefault("SOVEREIGN_NO_LLM", "1")

import main  # noqa: E402  - boots the world copy exactly as uvicorn would
from db import probe_harness as ph  # noqa: E402
from db import generate_on_demand as god  # noqa: E402
from db import poi_generator as pg  # noqa: E402
from db import town_layout as tl  # noqa: E402
from db import town_growth as tg  # noqa: E402

conn = main.conn


def rows(q, p=None):
    return ph.rows(conn, q, p)


def blob_of(sid):
    r = rows("MATCH (s:LocationNode {id: $id}) RETURN s.blob", {"id": sid})
    return json.loads(r[0][0] or "{}") if r else {}


def set_blob(sid, b):
    conn.execute("MATCH (s:LocationNode {id: $id}) SET s.blob = $b", {"id": sid, "b": json.dumps(b)})


def paths(sid):
    d = god._tier3()
    return os.path.join(d, sid + "_layout.json"), os.path.join(d, sid + "_heightmap.bin")


def drop(sid):
    for p in paths(sid):
        try:
            os.remove(p)
        except OSError:
            pass


def have(sid):
    return os.path.exists(paths(sid)[0])


def read_bytes(sid):
    out = []
    for p in paths(sid):
        with open(p, "rb") as f:
            out.append(f.read())
    return out


# ---- the cast: unraised places with a setting, stamped v2 on the copy (the testbed may be v1)
raised = {r[0] for r in rows("MATCH (s:LocationNode)-[:CONTAINS]->(b:LocationNode) "
                             "WHERE s.type IN ['Settlement', 'Village'] AND b.type = 'Structure' "
                             "RETURN DISTINCT s.id")}
cast = []
for sid, typ, name, raw in rows("MATCH (s:LocationNode) WHERE s.type IN ['Settlement', 'Village'] "
                                "RETURN s.id, s.type, s.name, s.blob ORDER BY s.id"):
    b = json.loads(raw or "{}")
    st = b.get("setting")
    if sid in raised or not isinstance(st, dict) or (st.get("castle") or {}).get("fit_rule"):
        continue
    cast.append({"id": sid, "type": typ, "name": name, "blob": b})
check("cast: the world has unraised places with a setting", len(cast) >= 8, str(len(cast)))
coastal = [p for p in cast if p["type"] == "Settlement" and p["blob"].get("has_sea")]
villages = [p for p in cast if p["type"] == "Village"]
others = [p for p in cast if p not in coastal and p not in villages]
pick = (coastal[:2] + others[:2] + villages[:2])
pick += [p for p in cast if p not in pick][:max(0, 6 - len(pick))]
pick.sort(key=lambda p: p["id"])
print(f"NOTE cast: {len(coastal)} coastal towns in the world; {sum(1 for p in pick if p in coastal)} among the 6 picked")
for p in pick:
    b = p["blob"]
    st = dict(b.get("setting") or {})
    st["v"] = 2
    st["seat"] = bool(b.get("seat"))
    b["setting"] = st
    b["layout_version"] = 2
    set_blob(p["id"], b)
    drop(p["id"])
    p["kind"] = tl.kind_for(p["type"], b, p["name"])

# ===== E: forge-saved == lazy ======================================================================
for p in pick:
    sid = p["id"]
    lay, hf = tl.plan_v2(sid, p["kind"], blob_of(sid), heightfield=True)
    ok = pg.POIGenerator.save_forged_layout({"id": sid, "name": p["name"]}, lay, hf)
    saved = read_bytes(sid) if ok else None
    drop(sid)
    god.ensure_layout_geometry(conn, sid, fit=False)
    lazy = read_bytes(sid) if have(sid) else None
    check(f"E {p['kind']} {p['name']}: the forge's saved layout and heightmap equal the lazy draw's",
          bool(ok and saved and saved == lazy), f"saved={ok}")
    drop(sid)

# ===== P / O: the gate ============================================================================
def entry_of(p, charter=None, cid="cty_x"):
    return {"node": {"id": p["id"], "type": p["type"], "name": p["name"], "blob": blob_of(p["id"])},
            "cid": cid, "charter": charter or p["kind"]}


gen_on = pg.POIGenerator([], [], save_layouts=True)
gen_off = pg.POIGenerator([], [])
P0 = pick[0]
check("O the gate says ok for a plain place", gen_on._layout_save_state(entry_of(P0)) == "ok")
check("O save_layouts defaults to False and saves nothing",
      gen_off.save_layouts is False and gen_off._layout_save_state(entry_of(P0)) == "off")
gen_act = pg.POIGenerator([], [], save_layouts=True, active_counties={"cty_x"})
check("O an active county's place is left to _materialize_detailed",
      gen_act._layout_save_state(entry_of(P0)) == "active")
wrong = "City" if P0["kind"] != "City" else "Town"
check("O a charter that differs from kind_for is not cached (synthetic: the forge never mismatched here)",
      gen_on._layout_save_state(entry_of(P0, charter=wrong)) == "mismatch")
print("NOTE kind mismatch: only the synthetic case above occurred; no real place of the cast mismatched: "
      + str(all(gen_on._layout_save_state(entry_of(p)) == "ok" for p in pick)))

SEAT = pick[1]
b = blob_of(SEAT["id"])
b["setting"]["castle"] = {"fit_rule": 2, "fort_id": "fort_fake_seat", "tier": 1}
set_blob(SEAT["id"], b)
drop(SEAT["id"])
check("P a fit_rule seat is never saved by the forge gate", gen_on._layout_save_state(entry_of(SEAT)) == "pending")
bud = {"left": 5, "drawn": 0, "deferred": 0}
tg._SLOT_CACHE.pop(SEAT["id"], None)
check("P town_growth does not draw a pending seat and spends no budget",
      tg._house_slots(conn, SEAT["id"], bud) == [] and not have(SEAT["id"]) and bud["left"] == 5)
b["setting"].pop("castle")
set_blob(SEAT["id"], b)

# ===== C: the cap =================================================================================
four = [p["id"] for p in pick if p["id"] != SEAT["id"]][:4]


def draw_with(left):
    for sid in four:
        drop(sid)
        tg._SLOT_CACHE.pop(sid, None)
    bud = {"left": left, "drawn": 0, "deferred": 0} if left is not None else None
    for sid in four:
        tg._house_slots(conn, sid, bud)
    return [sid for sid in four if have(sid)], bud


none, bud0 = draw_with(0)
check("C cap 0: nothing drawn, every place deferred", none == [] and bud0["deferred"] == 4, str(bud0))
first, bud2 = draw_with(2)
check("C cap 2 over four uncached places: exactly the first two by id", first == four[:2]
      and bud2["drawn"] == 2 and bud2["deferred"] == 2, f"{first} {bud2}")
again, _b = draw_with(2)
check("C the same two on a second run", again == first)
check("C no budget (a raid or a probe asking): all four are drawn", draw_with(None)[0] == four)

# month_step: the game's call takes the cap; a probe's `only=` does not
BASE = datetime.date(1067, 3, 1)
ECON = {"counties": {}}
old_cap = tg.LAYOUT_DRAW_CAP
try:
    six = [p["id"] for p in pick]          # (every v2 place of the copy: the testbed is a v1 world)
    for sid in six:
        drop(sid)
        tg._SLOT_CACHE.pop(sid, None)
    # The world's own uncached, non-pending v2 places in month_step's order (ORDER BY id): on a v1
    # testbed these are the six stamped above; on a v2 world copy (no tier3 files) every place counts.
    from db import castle_fit as _cf
    all_v2 = [p[0] for p in tg._v2_places(conn)]
    expected = [sid for sid in all_v2 if not have(sid) and not _cf.pending_fort(conn, sid)][:2]
    for sid in expected:
        tg._SLOT_CACHE.pop(sid, None)
    pre_have = {sid for sid in all_v2 if have(sid)}
    tg.LAYOUT_DRAW_CAP = 2
    tg.month_step(conn, ECON, {}, {}, BASE)
    drawn = [sid for sid in all_v2 if sid in expected and have(sid)]
    newly = [sid for sid in all_v2 if have(sid) and sid not in pre_have and sid not in expected]
    check("C month_step draws at most the cap of uncached places, the first by id",
          len(expected) == 2 and drawn == expected and not newly, f"{drawn} vs {expected}; extra {newly}")
    for sid in expected + newly:
        drop(sid)
        tg._SLOT_CACHE.pop(sid, None)

    # A place put off by the cap still marks its county's ravaging seen (Carbon review: else _fire
    # burns its houses for that ravaging the month it is finally drawn, years later, in peace).
    cid_of = {p[0]: p[4] for p in tg._v2_places(conn)}
    victim = six[0]
    tg._SLOT_CACHE.pop(victim, None)
    rav_econ = {"counties": {cid_of[victim]: {"band": "enough", "ravaged_week": 5}}}
    fin = {}
    tg.LAYOUT_DRAW_CAP = 0
    tg.month_step(conn, rav_econ, {}, fin, BASE)
    rec = ((fin.get(tg.KEY) or {}).get("towns") or {}).get(victim) or {}
    check("C a place put off by the cap marks its county's ravaging seen",
          not have(victim) and int(rec.get("rw_seen") or 0) == 5, str(rec))
    for sid in six:
        drop(sid)
        tg._SLOT_CACHE.pop(sid, None)
    tg.month_step(conn, ECON, {}, {}, BASE, only=set(six))
    check("C month_step with only= is not capped", [sid for sid in six if have(sid)] == six)
finally:
    tg.LAYOUT_DRAW_CAP = old_cap
    for p in pick:
        drop(p["id"])

print(f"\n{len(PASSED)} passed, {len(FAILED)} failed")
if FAILED:
    print("FAILED: " + "; ".join(FAILED))
    sys.exit(1)
print("OK")
