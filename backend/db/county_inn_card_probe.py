"""
The inn on the county map tells you what it is (Living Inn epic) — the payload half,
db/county_inn_card.py through world_api.world_county.

  C0  substrate: county inns exist; every grade has a card label
  C1  an UNBUILT inn: `venue` on its member with exactly the promised fields, the
      grade the county gives (venues.county_inn_kind), NO sign yet (its structure's
      id is a fresh uuid the sign is keyed on), the common prices from the house's
      own price function, and no music (no taproom, no patrons)
  C2  world_county WRITES NOTHING: no structure is raised for the unbuilt inn, and
      the node/structure/blob state is the same after as before
  C3  a BUILT inn: the sign is the structure blob's, the grade its venue_kind,
      the prices at ITS grade; two reads are the same dict (deterministic)
  C4  an OLD blob (no venue_kind, no sign_name — and, separately, no sign only):
      the card answers with what venue_of will write (county_inn_kind / sign_name
      of the structure id) and the blob is STILL as it was after the read
  C5  the music line follows venue_life's evening: true on a night the inn has a
      performer, false on one it has none (days swept on the probe's own clock);
      a stubbed evening proves the wiring where the world's own never plays
  C6  only a Traveler's Inn carries `venue`; a failing read never fails the county

Runs on a COPY of the world (the runner hands one):
    backend\\.venv\\Scripts\\python.exe backend\\db\\run_probes.py --probe county_inn_card_probe
"""
import datetime
import json
import os
import sys
import threading
import time

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

PASSED, FAILED = [], []


def check(name, cond, detail=""):
    (PASSED if cond else FAILED).append(name)
    print(("PASS " if cond else "FAIL ") + name + (f" — {detail}" if detail and not cond else ""))


if not os.environ.get("SOVEREIGN_WORLD_DIR"):
    print("REFUSING: SOVEREIGN_WORLD_DIR unset — use run_probes.py.")
    sys.exit(2)
os.environ.setdefault("SOVEREIGN_NO_LLM", "1")

import main  # noqa: E402
import world_api  # noqa: E402
from db import county_inn_card as cic  # noqa: E402
from db import finance_model as fm  # noqa: E402
from db import generate_on_demand as god  # noqa: E402
from db import inn_catchment as ic  # noqa: E402
from db import trade_catalog as tc  # noqa: E402
from db import venue_life as vl  # noqa: E402
from db import venues  # noqa: E402

conn = main.conn
VENUE_KEYS = {"sign_name", "kind", "grade_label", "ale_price_text", "room_from_text", "music_tonight"}


def rows(q, p=None):
    res = conn.execute(q, p or {})
    out = []
    while res.has_next():
        out.append(res.get_next())
    return out


def structures_of(poi):
    return rows("MATCH (p:LocationNode {id: $p})-[:CONTAINS]->(s:LocationNode) "
                "WHERE s.type = 'Structure' RETURN s.id, s.blob ORDER BY s.id", {"p": poi})


def snapshot():
    """Everything a read might wrongly have written to the places of the world."""
    return (
        rows("MATCH (n:LocationNode) RETURN count(n)")[0][0],
        rows("MATCH (n:LocationNode) WHERE n.type = 'Structure' RETURN count(n)")[0][0],
        rows("MATCH (c:Character) RETURN count(c)")[0][0],
        rows("MATCH (n:LocationNode) WHERE n.type = 'Structure' "
             "RETURN n.id, n.blob ORDER BY n.id"),
        rows("MATCH (g:GameState) RETURN g.current_date, g.current_time"),
    )


def county_of_inn(poi):
    cid = venues.county_inn_context(conn, poi)["county_id"]
    return cid


def inn_member(poi):
    cid = county_of_inn(poi)
    if not cid:
        return None, None
    cty = world_api.world_county(cid)
    return next((m for m in cty["members"] if m["id"] == poi), None), cty


def set_clock(d, minute=1200):
    conn.execute("MATCH (g:GameState) SET g.current_date = $d, g.current_time = $t",
                 {"d": d, "t": int(minute)})


vl.reset_caches()
ic.reset()
TODAY = rows("MATCH (g:GameState) RETURN g.current_date")[0][0] or datetime.date(1066, 3, 1)
if isinstance(TODAY, datetime.datetime):
    TODAY = TODAY.date()
inns = rows("MATCH (p:LocationNode) WHERE p.type = \"Traveler's Inn\" "
            "RETURN p.id, p.name ORDER BY p.id")

# ---------------------------------------------------------------------------
# C0 substrate
# ---------------------------------------------------------------------------
check("C0 county inns exist", len(inns) >= 2, f"{len(inns)}")
check("C0 every grade has a card label", set(cic.GRADE_LABEL) == set(venues.KINDS)
      and cic.GRADE_LABEL == {"alehouse": "an alehouse", "inn": "an inn",
                              "coaching_inn": "a coaching inn", "great_tavern": "a great tavern"})
if len(inns) < 2:
    print(f"\n{len(PASSED)} passed, {len(FAILED)} failed")
    sys.exit(1)

# The unbuilt inn is one that has no structure and sits in a county we can read.
unbuilt = [(p, n) for p, n in inns if not structures_of(p) and county_of_inn(p)]
check("C0 an inn nobody has entered, in a readable county", bool(unbuilt), f"{len(unbuilt)}")
if not unbuilt:
    print(f"\n{len(PASSED)} passed, {len(FAILED)} failed")
    sys.exit(1)
U_POI, U_NAME = unbuilt[0]
# The inn that gets built prefers one with villages to give it regulars (C5).
rest = [(p, n) for p, n in unbuilt if p != U_POI]
B_POI, B_NAME = next(((p, n) for p, n in rest if ic.buildable(conn, p)), rest[0] if rest else (None, None))
check("C0 a second unbuilt inn to build", B_POI is not None)
if B_POI is None:
    print(f"\n{len(PASSED)} passed, {len(FAILED)} failed")
    sys.exit(1)

# ---------------------------------------------------------------------------
# C1 / C2 — the unbuilt inn, and the read that writes nothing
# ---------------------------------------------------------------------------
before = snapshot()
t0 = time.perf_counter()
member, cty = inn_member(U_POI)
dt_unbuilt = time.perf_counter() - t0
after = snapshot()
v = (member or {}).get("venue")
print(f"NOTE: world_county of {U_NAME}'s county: {dt_unbuilt:.3f}s; venue = {v}")
check("C1 the unbuilt inn's member carries `venue`", isinstance(v, dict))
v = v or {}
check("C1 exactly the promised fields", set(v) == VENUE_KEYS, f"{sorted(v)}")
check("C1 the sign is known before the building stands (keyed on the map point)",
      bool(v.get("sign_name")) and v.get("sign_name") == venues.sign_name(U_POI))
want_kind = venues.county_inn_kind(conn, U_POI)
check("C1 the grade is the one the county gives", v.get("kind") == want_kind, f"{v.get('kind')} vs {want_kind}")
check("C1 the label names the grade", v.get("grade_label") == cic.GRADE_LABEL.get(want_kind))

QKEY = tc.price_quarter_key(TODAY)


def expect_price(poi, key, kind):
    # the county the HOUSE prices by: the structure's CONTAINS chain up to a
    # county, else the county at its map point (venue_facts._county_of), with live econ scarcity
    from db import rider_fog, venue_facts
    county = rider_fog._county_of_place(conn, poi)
    return fm.fmt_lsd(venue_facts.price(conn, poi, key, gentry=False,
                                        prof=venues.PROFILES[kind], county_id=county))


check("C1 ale is the common price at this house's grade",
      v.get("ale_price_text") == expect_price(U_POI, "ale_cup", want_kind),
      f"{v.get('ale_price_text')} vs {expect_price(U_POI, 'ale_cup', want_kind)}")
check("C1 beds from the loft price at this house's grade",
      v.get("room_from_text") == expect_price(U_POI, "bed_loft", want_kind),
      f"{v.get('room_from_text')} vs {expect_price(U_POI, 'bed_loft', want_kind)}")
check("C1 no music at a house with no taproom yet", v.get("music_tonight") is False)
check("C2 world_county wrote nothing (counts, every structure blob, the clock)", before == after)
check("C2 ...and raised no building for the unbuilt inn", structures_of(U_POI) == [])
member2, _ = inn_member(U_POI)
check("C1 deterministic: a second read is the same card", (member2 or {}).get("venue") == v)

# ---------------------------------------------------------------------------
# C3 — a built inn
# ---------------------------------------------------------------------------
built = god.ensure_poi_structures(conn, B_POI)
check("C3 the inn is raised", len(built) == 1, f"{built}")
B_SID = built[0]["id"]
b_blob = json.loads(structures_of(B_POI)[0][1])
before = snapshot()
t0 = time.perf_counter()
member, cty = inn_member(B_POI)
dt_built = time.perf_counter() - t0
after = snapshot()
bv = (member or {}).get("venue") or {}
print(f"NOTE: world_county with a built inn ({B_NAME}), cold evening: {dt_built:.3f}s")
check("C3 exactly the promised fields", set(bv) == VENUE_KEYS, f"{sorted(bv)}")
check("C3 the sign is the structure's own", bv.get("sign_name") == b_blob.get("sign_name")
      and bv.get("sign_name") == venues.sign_name(B_POI),f"{bv.get('sign_name')} vs {b_blob.get('sign_name')}")
check("C3 the grade is its stored venue_kind", bv.get("kind") == b_blob.get("venue_kind"))
check("C3 prices at its own grade",
      bv.get("ale_price_text") == expect_price(B_POI, "ale_cup", bv.get("kind"))
      and bv.get("room_from_text") == expect_price(B_POI, "bed_loft", bv.get("kind")))
check("C3 the read wrote nothing", before == after)
member_b2, _ = inn_member(B_POI)
check("C3 deterministic across reads", (member_b2 or {}).get("venue") == bv)
check("C3 the card's lodging price is the house's own (venue_facts.price, common rate)",
      bv.get("room_from_text") == fm.fmt_lsd(
          __import__("db.venue_facts", fromlist=["price"]).price(conn, B_SID, "bed_loft", gentry=False)))

# The unbuilt inn, now raised: what its card promised is what stands.
built_u = god.ensure_poi_structures(conn, U_POI)
member_u, _ = inn_member(U_POI)
uv = (member_u or {}).get("venue") or {}
check("C3 the promise kept: once raised, the same grade, the same prices, the same sign",
      uv.get("kind") == v.get("kind") and uv.get("ale_price_text") == v.get("ale_price_text")
      and uv.get("room_from_text") == v.get("room_from_text") and bool(uv.get("sign_name"))
      and uv.get("sign_name") == v.get("sign_name"), f"{v} -> {uv}")
vf = __import__("db.venue_facts", fromlist=["price"])
check("C3 ...and the card's ale is what the board charges (common rate)",
      uv.get("ale_price_text") == fm.fmt_lsd(vf.price(conn, built_u[0]["id"], "ale_cup", gentry=False)))

# ---------------------------------------------------------------------------
# C4 — an old blob: answered by pure functions, never written back
# ---------------------------------------------------------------------------


def set_blob(sid, blob):
    conn.execute("MATCH (n:LocationNode {id: $id}) SET n.blob = $b", {"id": sid, "b": json.dumps(blob)})


stripped = dict(b_blob)
for k in ("venue_kind", "venue_grade", "sign_name"):
    stripped.pop(k, None)
set_blob(B_SID, stripped)
before_blob = structures_of(B_POI)[0][1]
before = snapshot()
member, _ = inn_member(B_POI)
ov = (member or {}).get("venue") or {}
after_blob = structures_of(B_POI)[0][1]
check("C4 an ungraded old blob: the county's grade and the sign venue_of will write",
      ov.get("kind") == venues.county_inn_kind(conn, B_POI) and ov.get("sign_name") == venues.sign_name(B_SID),
      f"{ov}")
check("C4 ...and the blob is untouched by the read", before_blob == after_blob and before == snapshot())
no_sign = dict(b_blob)
no_sign.pop("sign_name", None)
set_blob(B_SID, no_sign)
before_blob = structures_of(B_POI)[0][1]
member, _ = inn_member(B_POI)
sv = (member or {}).get("venue") or {}
check("C4 a graded blob with no sign: its kind kept, the sign derived, nothing written",
      sv.get("kind") == b_blob.get("venue_kind") and sv.get("sign_name") == venues.sign_name(B_SID)
      and structures_of(B_POI)[0][1] == before_blob)
wrote = venues.venue_of(conn, B_SID)
check("C4 what venue_of later writes is the sign the card showed",
      wrote is not None and wrote["sign_name"] == sv.get("sign_name"))
set_blob(B_SID, b_blob)

# ---------------------------------------------------------------------------
# C5 — the music line
# ---------------------------------------------------------------------------
# Give the inn its regulars (the villages round it) so an evening can seat a
# performer; sweep a month on the probe's own clock and compare each night.
try:
    made = ic.build_for_inn(B_POI, "probe", get_conn=lambda: conn, lock=threading.Lock(), pause_s=0.0)
    print(f"NOTE: built {len(made)} village(s) round {B_NAME}")
except Exception as exc:
    print(f"NOTE: regulars not built ({exc})")
vl.reset_caches()
agree, nights_true, nights_false = True, 0, 0
sweep_dt = []
for k in range(45):
    day = TODAY + datetime.timedelta(days=k)
    set_clock(day)
    t = vl.tonight_for_venue(conn, B_SID, day)
    expect = bool((t or {}).get("performer"))
    t1 = time.perf_counter()
    member, _ = inn_member(B_POI)
    sweep_dt.append(time.perf_counter() - t1)
    got = ((member or {}).get("venue") or {}).get("music_tonight")
    if got is not expect:
        agree = False
        print(f"  night {day}: card {got} vs evening {expect}")
    nights_true += 1 if expect else 0
    nights_false += 0 if expect else 1
print(f"NOTE: world_county per night with regulars built: first {sweep_dt[0]:.3f}s, "
      f"max {max(sweep_dt):.3f}s, median {sorted(sweep_dt)[len(sweep_dt)//2]:.3f}s")
print(f"NOTE: {nights_true} nights with a performer, {nights_false} without, over 45")
check("C5 the music line follows the evening, night by night (real evenings)", agree)
set_clock(TODAY)

real = vl.tonight_for_venue
try:
    vl.tonight_for_venue = lambda c, sid, day: {"performer": {"cid": "x", "instrument": "lute"}}
    m_true, _ = inn_member(B_POI)
    vl.tonight_for_venue = lambda c, sid, day: {"performer": None}
    m_false, _ = inn_member(B_POI)
    vl.tonight_for_venue = lambda c, sid, day: (_ for _ in ()).throw(RuntimeError("boom"))
    m_boom, _ = inn_member(B_POI)
finally:
    vl.tonight_for_venue = real
check("C5 a performer tonight reads true, none reads false (stubbed evening)",
      m_true["venue"]["music_tonight"] is True and m_false["venue"]["music_tonight"] is False)
check("C5 an evening that cannot be read says nothing (false), the card still stands",
      m_boom["venue"]["music_tonight"] is False and m_boom["venue"]["sign_name"] == b_blob.get("sign_name"))

# ---------------------------------------------------------------------------
# C6 — only inns; a failing read never fails the county
# ---------------------------------------------------------------------------
others = [m for m in cty["members"] if m["type"] != "Traveler's Inn"]
check("C6 no other member carries a venue", all("venue" not in m for m in others), f"{len(others)} others")
real_card = cic.venue_card
try:
    cic.venue_card = lambda c, p: (_ for _ in ()).throw(RuntimeError("boom"))
    member, cty2 = inn_member(B_POI)
finally:
    cic.venue_card = real_card
check("C6 a venue read that throws leaves the inn without one, the county whole",
      member is not None and "venue" not in member and bool(cty2["members"]))

print(f"\n{len(PASSED)} passed, {len(FAILED)} failed")
sys.exit(1 if FAILED else 0)
