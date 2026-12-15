"""
town_court_probe.py - THE LORD HOLDS COURT IN TOWN (Living Towns 7c, db/town_court.py).

Offline, on a COPY of the world (no server; the model is off; the elbow's staging is stubbed as petitions_probe's is):
    backend\\.venv\\Scripts\\python.exe backend\\db\\run_probes.py --probe town_court_probe

The cast is FIXTURES in the lord's seat county: a Settlement with a Town Hall (a street door into its Hall), a house,
a reeve and four written townsfolk, so the probe holds on any world.

  A  where: the Hall (the street door's room) of a Town Hall in a county the lord holds - not its counting room,
     not a keep room, not a county that is another lord's; the hours; the offer reads the town's docket
  B  the docket: the county's cases that BELONG to the town (a party who lives there, or the deed done there),
     not a stranger's
  C  the sitting: /api/town_court/convene opens the moot's own register with the PLAYER judging, the REEVE in the
     chair, in a town_court_sitting that is not a moot_sitting; the Hall is not cleared; the shire is not offered;
     a second convene is refused while it sits
  D  presence multiplies a deed: a doom given in the Hall is a public `judgement` deed seen first-hand by the
     WRITTEN souls standing there (not the thin, not the accused); the doom's reading rides the facts; a bind-over is
     no judgement; the same doom at the keep's moot is no deed
  E  the rising: adjourn resolves the sitting, spends the hall's orders, lifts the register; a later sitting the
     same day is a new one, three at most
  F  the open Hall: no matter before him, the Hall is opened to the town (no register), and the unconvened sitting
     runs out its window without dooming anything behind his back
  G  the walk-up petitioners: in the Hall during the reeve's office hours, or while his court sits, a written soul
     of the town with a real grievance (the petitions machinery's own sources) comes to him IN PERSON (no letter),
     one at a time, once; a court day widens the dice; never at night, never at the keep, never in a sitting, a
     talk or in another lord's county; a petitioner who could not reach him goes home
"""
import datetime
import json
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

if not os.environ.get("SOVEREIGN_WORLD_DIR"):
    print("REFUSING to run: SOVEREIGN_WORLD_DIR unset - use run_probes.py "
          "(the live world must never be opened by a probe).")
    sys.exit(2)
os.environ.setdefault("SOVEREIGN_NO_LLM", "1")
os.environ.setdefault("SOVEREIGN_ACCOST_P", "0")
os.environ.setdefault("SOVEREIGN_INTRO_DONE", "1")

import main as m  # noqa: E402
import parley_session as ps  # noqa: E402
from fastapi import HTTPException  # noqa: E402

from db import clergy_gen  # noqa: E402
from db import council_session as cs  # noqa: E402
from db import deeds  # noqa: E402
from db import drama_engine as de  # noqa: E402
from db import idle_engine as ie  # noqa: E402
from db import justice_engine as je  # noqa: E402
from db import matters  # noqa: E402
from db import moot_session as ms  # noqa: E402
from db import petitions  # noqa: E402
from db import probe_harness  # noqa: E402
from db import render_ride  # noqa: E402
from db import reeves  # noqa: E402
from db import town_court as tc  # noqa: E402
from db import virtues  # noqa: E402
from db.placeholder_generator import generate_dob, insert_placeholder_char  # noqa: E402
from db.probe_fixtures import create_full  # noqa: E402

PASSED, FAILED = [], []


def check(name, cond, detail=""):
    (PASSED if cond else FAILED).append(name)
    print(("PASS " if cond else "FAIL ") + name + (f" - {detail}" if detail and not cond else ""), flush=True)


def rows(q, p=None):
    res = m.conn.execute(q, p or {})
    out = []
    while res.has_next():
        out.append(res.get_next())
    return out


probe_harness.assert_single_identity()
conn = m.conn
pid = matters.player_id(conn)
if not pid:
    print("SKIP: no player character")
    sys.exit(0)
COUNTY = render_ride.seat_county(conn, pid)
if not COUNTY or not je._county_lord(conn, COUNTY)[2]:
    print("SKIP: the player holds no seat county on this world")
    sys.exit(0)
KEEP_ROOMS = [r[0] for r in rows(
    "MATCH (c:LocationNode {id: $c})-[:CONTAINS]->(f:LocationNode)-[:CONTAINS]->(:LocationNode)"
    "-[:CONTAINS]->(r:LocationNode) WHERE f.type = 'Fortification' AND r.type = 'Room' "
    "RETURN r.id ORDER BY r.id", {"c": COUNTY})]
if not KEEP_ROOMS:
    print("SKIP: the seat county has no keep rooms")
    sys.exit(0)
KEEP_ROOM = KEEP_ROOMS[0]
STRANGER = next((r[0] for r in rows(
    "MATCH (c:Character) WHERE coalesce(c.is_dead, false) = false AND NOT 'Player' IN c.roles "
    "AND coalesce(c.is_placeholder, false) = false RETURN c.id ORDER BY c.id")), None)
if not STRANGER:
    print("SKIP: no other written soul on this world")
    sys.exit(0)

today_row = rows("MATCH (g:GameState) RETURN g.current_date")
D0 = (today_row[0][0].toordinal() if today_row and today_row[0][0] else 389000) + 1
DAY_MIN = D0 * 1440


def set_abs(minute):
    conn.execute("MATCH (g:GameState) SET g.current_date = $d, g.current_time = $t",
                 {"d": datetime.date.fromordinal(int(minute) // 1440), "t": int(minute) % 1440})
    matters.bump_epoch()


def at(hour, minute=0, day=0):
    return (D0 + day) * 1440 + hour * 60 + minute


# ----------------------------------------------------------------------- the fixtures
SID, STRUCT, HALL, COUNT, HOUSE, HOUSE_ROOM = ("tcp_town", "tcp_hall", "tcp_hall_hall", "tcp_hall_count",
                                               "tcp_house", "tcp_house_room")


def node(nid, name, typ, blob=None, w=20.0):
    create_full(conn, "LocationNode", {"id": nid, "name": name, "type": typ, "width": w, "height": w,
                                       "blob": json.dumps(blob or {})})


def contain(a, b):
    conn.execute("MATCH (s:LocationNode {id: $s}), (b:LocationNode {id: $b}) CREATE (s)-[:CONTAINS]->(b)",
                 {"s": a, "b": b})


node(SID, "Courtby", "Settlement", {"kind": "Town"})
contain(COUNTY, SID)
node(STRUCT, "Town Hall", "Structure", {"charter_subcategory": "Town Hall", "charter_category": "Civic"})
contain(SID, STRUCT)
node(HALL, "Hall", "Room")
node(COUNT, "Counting Room", "Room")
contain(STRUCT, HALL)
contain(STRUCT, COUNT)
conn.execute("MATCH (a:LocationNode {id: $a}), (b:LocationNode {id: $b}) CREATE (a)-[:CONNECTS_TO "
             "{locked: false, lock_dc: 0, path: '', kind: 'normal'}]->(b)", {"a": SID, "b": HALL})
conn.execute("MATCH (a:LocationNode {id: $a}), (b:LocationNode {id: $b}) CREATE (a)-[:CONNECTS_TO "
             "{locked: false, lock_dc: 0, path: '', kind: 'normal'}]->(b)", {"a": HALL, "b": COUNT})
node(HOUSE, "A House", "Structure", {"charter_category": "Residential"}, w=30.0)
contain(SID, HOUSE)
node(HOUSE_ROOM, "Hearth Room", "Room")
contain(HOUSE, HOUSE_ROOM)
tc.reset_memo()

TODAY_DATE = datetime.date.fromordinal(D0)


def mk_soul(cid, name, anchor, written=True, age=35):
    insert_placeholder_char(conn, cid, name, generate_dob(age, TODAY_DATE), "Male", is_noble=False,
                            roles=["Resident"])
    conn.execute("MATCH (c:Character {id: $c}) SET c.is_placeholder = $p", {"c": cid, "p": not written})
    clergy_gen._locate(conn, cid, anchor)
    return cid


REEVE = reeves.ensure_reeve(conn, SID)
ALICE = mk_soul("tcp_alice", "Alice Tanner", SID)
BOB = mk_soul("tcp_bob", "Bob Tanner", SID)
VERA = mk_soul("tcp_vera", "Vera Wright", SID)       # the wronged one
WIT = mk_soul("tcp_wit", "Wat Miller", SID)          # a bystander on the benches
THIN = mk_soul("tcp_thin", "A Thin Townsman", SID, written=False)
FAR = mk_soul("tcp_far", "Fenna Far", SID)           # written, in town, but not in the Hall
for c in (ALICE, BOB, VERA, WIT, THIN, FAR):
    conn.execute("MATCH (c:Character {id: $c}) SET c.gold = 50", {"c": c})
check("setup: the reeve is a living head of the fixture town", bool(REEVE))

locs = m.character_locations


def clear_cases():
    conn.execute("MATCH (k:CaseNode) WHERE k.id STARTS WITH 'case_tcp_' DELETE k")


def mk_case(key, crime, accused, accuser="", fort="", minted=None):
    clear = conn.execute("MATCH (k:CaseNode {id: $id}) DELETE k", {"id": f"case_{key}"})  # noqa: F841
    cid = je.mint_case(conn, key, crime, accused_id=accused, accuser_id=accuser, county_id=COUNTY,
                       fort_id=fort, minted_minute=minted if minted is not None else at(0) - 3000,
                       court="hall", state="accused", detail={})
    je.mark_lord_told(conn, cid, at(0))      # (the told rule is armed on a real world: he has heard of it)
    return je.case_of(conn, cid)


def stage_the_hall(extra=()):
    """The lord, the reeve and the parties stand in the Hall; the keep's stranger stays at the keep."""
    locs[pid] = HALL
    for c in (REEVE, ALICE, BOB, *extra):
        locs[c] = HALL


def end_court():
    """Whatever a section left open is risen, quietly."""
    if ps.formal_live():
        try:
            m._rise_the_moot(lord_present=True)
        except Exception as exc:
            print(f"   (end_court: {exc})")
    ps.set_formal(False)
    for s in tc.sittings_of(conn):
        tc.rise(conn, s, at(23), locations=locs, close_register=False, doom=False)


real_ai, real_ans = m.ai_client, m._llama_answers
m.ai_client = None
real_reck, real_mem = m.fire_reckoning, m.close_scene_memories
m.fire_reckoning = lambda *a, **k: None
m.close_scene_memories = lambda *a, **k: None

try:
    # =========================================================================== A
    print("\n--- A: where, and when ---")
    set_abs(at(10))
    hall = tc.hall_at_room(conn, HALL)
    check("A the Hall (the street door's room) of the Town Hall is a town court's, the county's lord the player",
          bool(hall) and hall["is_player"] and hall["settlement_id"] == SID and hall["county_id"] == COUNTY
          and hall["room_id"] == HALL and hall["town_name"] == "Courtby", str(hall))
    check("A ...not its counting room, not a keep room, not a house's room",
          tc.hall_at_room(conn, COUNT) is None and tc.hall_at_room(conn, KEEP_ROOM) is None
          and tc.hall_at_room(conn, HOUSE_ROOM) is None and tc.hall_at_room(conn, "") is None)
    real_cl = je._county_lord
    je._county_lord = lambda c, county: ("someone_else", "t_x", False, None)
    try:
        chk_other = tc.convene_check(conn, HALL, at(10))
        offer_other = tc.offer_for(conn, HALL, at(10))
    finally:
        je._county_lord = real_cl
    check("A ...another lord's county: refused, nothing offered",
          not chk_other["ok"] and offer_other is None, str(chk_other))
    chk_night = tc.convene_check(conn, HALL, at(3))
    chk_late = tc.convene_check(conn, HALL, at(21))
    check("A the Hall is shut at night: refused at 03:00 and 21:00, open at ten and at seven",
          not chk_night["ok"] and not chk_late["ok"] and tc.convene_check(conn, HALL, at(10))["ok"]
          and tc.convene_check(conn, HALL, at(7))["ok"], str((chk_night, chk_late)))
    try:
        locs[pid] = KEEP_ROOM
        m.town_court_convene(m.MootConvene())
        refused = False
    except HTTPException as exc:
        refused = exc.status_code == 409
    check("A /api/town_court/convene is refused from a keep room", refused)
    check("A ...and the keep's room offers no town court", m._town_court_here_payload(KEEP_ROOM, at(10)) is None)

    # =========================================================================== B
    print("\n--- B: the town's docket ---")
    clear_cases()
    c_party = mk_case("tcp_theft", "theft", BOB, accuser=ALICE)                      # both live in the town
    c_fort = mk_case("tcp_trespass", "trespass", STRANGER, fort=SID)                 # done in the town
    c_other = mk_case("tcp_other", "theft", STRANGER, accuser=STRANGER)              # nothing to do with it
    docket = tc.town_docket(conn, hall, at(10))
    ids = [k["id"] for k in docket]
    check("B the town's docket holds the case whose parties live there and the one done there",
          c_party["id"] in ids and c_fort["id"] in ids, str(ids))
    check("B ...and not a stranger's", c_other["id"] not in ids, str(ids))
    check("B the keep's own docket (the weekly moot's) still holds all three - the town's court takes none away",
          {c_party["id"], c_fort["id"], c_other["id"]} <= {k["id"] for k in je.moot_docket(conn, COUNTY)})
    locs[pid] = HALL
    off = m._town_court_here_payload(HALL, at(10))
    check("B the Hall offers the court: the town, the reeve in the chair, two to hear, not yet opened",
          bool(off) and off["here"] and off["town_name"] == "Courtby" and off["heard"] == 2 and off["read"] == 0
          and off["chair_name"] and not off["opened"] and not off["live"], str(off))

    # =========================================================================== C
    print("\n--- C: the sitting ---")
    stage_the_hall(extra=(WIT, THIN))
    locs[FAR] = HOUSE_ROOM
    set_abs(at(10))
    ps.set_formal(False)
    cv = m.town_court_convene(m.MootConvene())
    check("C the court convenes with the reeve and the parties in the Hall", cv.get("convened") is True
          and cv.get("kind") == "town_court" and cv["chair"]["cid"] == REEVE, str(cv)[:300])
    st_ev = ps.formal_state().get("ev_id") or ""
    check("C the register is the moot's COURT: the PLAYER judges, the reeve chairs",
          ps.formal_is_court() and ps.formal_judge() == pid and ps.formal_chair() == REEVE
          and tc.is_town_ev(st_ev), str(ps.formal_state()))
    sit = tc.sitting_of(conn, st_ev)
    check("C a town_court_sitting (never a moot_sitting, so neither the keep's moot nor the shire sees it)",
          bool(sit) and rows("MATCH (e:EventNode {id: $i}) RETURN e.type", {"i": st_ev})[0][0] == "town_court_sitting"
          and not ms.sittings(conn, SID) and not rows(
              "MATCH (e:EventNode) WHERE e.type = 'moot_sitting' AND e.id = $i RETURN e.id", {"i": st_ev}),
          str(sit))
    check("C ...heard both of the town's cases, convened, with the reeve, the parties in the cast",
          set(sit["detail"]["heard"]) == {c_party["id"], c_fort["id"]} and sit["detail"]["convened"] is True
          and {REEVE, ALICE, BOB} <= set(sit["detail"]["cast"]) and pid not in sit["detail"]["cast"],
          str(sit["detail"]))
    check("C the Hall was NOT cleared: the bystanders are still on the benches",
          locs.get(WIT) == HALL and locs.get(THIN) == HALL)
    state = m._moot_state()
    check("C the court strip is the moot's: the lord a judge, the first matter called, the doom chips",
          state.get("live") and state.get("court_role") == "judge" and state.get("kind") is None
          and (state.get("case") or {}).get("case_id") in (c_party["id"], c_fort["id"])
          and any(c["kind"] == "doom" for c in state.get("chips") or []), str(state)[:300])
    check("C the room reads 'live', and no shire is offered", (m._town_court_here_payload(HALL, at(10)) or {}).get("live")
          is True and m._shire_here_payload(HALL, at(10)) is None)
    try:
        m.town_court_convene(m.MootConvene())
        again = False
    except HTTPException as exc:
        again = exc.status_code == 409
    check("C a second convene is refused while it sits", again)

    # =========================================================================== D
    print("\n--- D: presence multiplies a deed ---")
    called = (ps.court_state() or {}).get("called")
    first = je.case_of(conn, called)
    d1 = m.moot_doom(m.MootDoom(verb="doom_bot"))
    check("D the lord dooms the called matter from the chair", d1.get("ok") is True, str(d1)[:200])
    did = f"deed_judgement_{called}"
    deed = deeds.get(conn, did)
    check("D ...a public `judgement` deed, the lord its actor, the doom's reading in the facts",
          bool(deed) and deed["kind"] == "judgement" and "plain" in (deed.get("facts") or ())
          and deeds.via_of(conn, pid, did) == "did", str(deed))
    seen = {r[0] for r in rows("MATCH (c:Character)-[k:KNOWS_DEED]->(d:Deed {id: $d}) WHERE k.via = 'saw' "
                               "RETURN c.id ORDER BY c.id", {"d": did})}
    check("D ...seen first-hand by the WRITTEN souls standing in the Hall (the accuser, the bystander)",
          {ALICE, WIT} <= seen, str(seen))
    check("D ...not the thin townsman (nor the thin reeve), not the accused, not a written soul elsewhere in town",
          THIN not in seen and REEVE not in seen and first["accused_id"] not in seen and FAR not in seen,
          str(seen))
    check("D the reading: a hanging is severe (shows Just, betrays Compassionate), a pardon mercy, a bind-over none",
          virtues.deed_virtues_for("judgement", ["severe"]) == (("Just",), ("Compassionate",))
          and virtues.deed_virtues_for("judgement", ["mercy"]) == (("Compassionate", "Forgiving"), ())
          and virtues.deed_virtues_for("judgement", ["plain"]) == (("Just",), ())
          and tc.reading_of("hang") == "severe" and tc.reading_of("pardon") == "mercy"
          and tc.reading_of("acquit") == "cleared" and tc.reading_of("bot") == "plain"
          and tc.reading_of("bind_over") is None)
    # D2 (deeds-book P7): a bind-over still records no judgement; the keep's moot records one too
    case2 = je.case_of(conn, c_party["id"] if called != c_party["id"] else c_fort["id"])
    none_bind = tc.witness_judgement(conn, st_ev, case2, "bind_over", pid, at(10), locs, HALL)
    no_deed_after_bind = not deeds.get(conn, f"deed_judgement_{case2['id']}")
    keep_w = tc.witness_judgement(conn, "ev_moot_somewhere_1", case2, "pardon", pid, at(10), locs, HALL)
    check("D ...a bind-over records no judgement, and the keep's moot records one too",
          none_bind is None and no_deed_after_bind and bool(keep_w)
          and keep_w["deed"] == f"deed_judgement_{case2['id']}"
          and bool(deeds.get(conn, f"deed_judgement_{case2['id']}")))
    d2 = m.moot_doom(m.MootDoom(verb="pardon"))
    did2 = f"deed_judgement_{case2['id']}"
    deed2 = deeds.get(conn, did2)
    check("D the second doom, a pardon, is its own deed read as mercy",
          d2.get("ok") is True and bool(deed2) and "mercy" in (deed2.get("facts") or ()), str(deed2))
    again_w = tc.witness_judgement(conn, st_ev, case2, "pardon", pid, at(10), locs, HALL)
    check("D witnessing the same doom twice makes one deed (idempotent)",
          bool(again_w) and again_w["deed"] == did2 and len(rows(
              "MATCH (d:Deed) WHERE d.id = $d RETURN d.id", {"d": did2})) == 1)

    # =========================================================================== E
    print("\n--- E: the rising ---")
    out = m.moot_adjourn()
    sit = tc.sitting_of(conn, st_ev)
    check("E adjourn rises the court: the sitting resolved, the register lifted",
          out.get("adjourned") is True and sit["state"] == "resolved" and not ps.formal_live(), str(out)[:200])
    check("E ...and the cast kept in the Hall by the summons are no longer held (the hall's orders spent)",
          cs.release_the_hall(conn, HALL) == 0)
    clear_cases()
    chk2 = tc.convene_check(conn, HALL, at(11))
    check("E a second sitting the same day is allowed, a new one", chk2["ok"] and chk2["sitting"] is None)
    s2 = tc.open_sitting(conn, chk2, at(11), locs)
    check("E ...its id counts the day's sittings", s2["id"] == tc.event_id(SID, D0, 2), s2["id"])
    tc.rise(conn, s2, at(11, 5), locations=locs, close_register=False, doom=False)
    s3 = tc.open_sitting(conn, tc.convene_check(conn, HALL, at(12)), at(12), locs)
    tc.rise(conn, s3, at(12, 5), locations=locs, close_register=False, doom=False)
    check("E ...and the fourth is refused: three sittings are enough for one day in one Hall",
          not tc.convene_check(conn, HALL, at(13))["ok"])

    # =========================================================================== F
    print("\n--- F: the open Hall ---")
    set_abs(at(10, day=1))
    stage_the_hall()
    pending = mk_case("tcp_late", "theft", BOB, accuser=ALICE, minted=at(0, day=1))
    cv0 = m.town_court_convene(m.MootConvene())
    check("F with a matter waiting the court convenes; risen, it can be opened again with none",
          cv0.get("convened") is True)
    # a by-face doer identified in a TOWN court is filed in ITS cast and sent for (moot_session only
    # knew the keep's moot_sitting: the town's sitting came back None and he was never summoned)
    ev0 = ps.formal_state().get("ev_id")
    locs[FAR] = HOUSE_ROOM
    si = ms.summon_identified(conn, ev0, FAR, at(10, 5, day=1), locs)
    sit0 = tc.sitting_of(conn, ev0)
    check("F summon_identified files a by-face doer in a TOWN court's cast and sends for him",
          si is not None and FAR in ((sit0 or {}).get("detail") or {}).get("cast", []), str(si))
    # FX4 B1: a town has no castle roof - the by-face doer was never "found" (fort_of_room is None
    # in every town room), so every by-face case lapsed. Presence is against the sitting's settlement.
    check("F by-face presence in a TOWN: a townsman under the settlement is found",
          je.doer_in_fort(conn, {"accused_id": FAR, "fort_id": ""}, locs, settlement_id=SID) is True)
    check("F ...and one who stands elsewhere is not",
          je.doer_in_fort(conn, {"accused_id": FAR, "fort_id": ""}, {FAR: "tcp_nowhere"}, settlement_id=SID) is False)
    check("F ...and an unfaced stuck summons still seats him (send_to), not left in his house",
          locs.get(FAR) == ((sit0 or {}).get("room_id") or "") or FAR in (si or {}).get("called", []),
          f"{locs.get(FAR)} {si}")
    m.moot_adjourn()
    clear_cases()
    cv1 = m.town_court_convene(m.MootConvene())
    check("F no matter before him: the Hall is opened to the town (no register, 'opened')",
          cv1.get("convened") is False and cv1.get("opened") is True and cv1.get("no_matters") is True
          and not ps.formal_live(), str(cv1)[:300])
    open_s = tc.live_sitting(conn, SID, at(10, 5, day=1))
    check("F ...a scheduled sitting stands for four hours", bool(open_s) and open_s["state"] == "scheduled"
          and open_s["ends_abs"] - open_s["abs_minute"] == tc.COURT_MIN
          and (m._town_court_here_payload(HALL, at(10, 5, day=1)) or {}).get("opened") is True)
    late = mk_case("tcp_laterr", "theft", BOB, accuser=ALICE, minted=at(10, 6, day=1))
    ref = tc.open_sitting(conn, tc.convene_check(conn, HALL, at(10, 10, day=1)), at(10, 10, day=1), locs)
    check("F a matter pressed since is heard when he opens again (an unconvened sitting is refreshed, not doubled)",
          ref["id"] == open_s["id"] and late["id"] in ref["detail"]["heard"], str(ref["detail"].get("heard")))
    # the sitting runs out its window: nothing is doomed behind his back
    swept = tc.sweep(conn, at(15, day=1), locs, force=True)
    after = je.case_of(conn, late["id"])
    check("F an unconvened sitting that runs out its window is closed and dooms NOTHING (the matter stays on the docket)",
          open_s["id"] in swept and tc.sitting_of(conn, open_s["id"])["state"] == "resolved"
          and after["state"] in je.DOCKET_STATES and not (after.get("detail_obj") or {}).get("doom_applied"),
          str((swept, after["state"])))

    # an EMPTY docket opened: the Hall is opened to the town and NOBODY is sent for (the cast would be the
    # reeve alone: he must not be called off the market to an empty bench under a two-hour order)
    end_court()
    clear_cases()
    set_abs(at(10, day=3))
    locs[pid] = HALL
    locs[REEVE] = HOUSE_ROOM
    from db import order_engine
    s_e = tc.open_sitting(conn, tc.convene_check(conn, HALL, at(10, day=3)), at(10, day=3), locs)
    check("F an empty docket opens the Hall to the town but sends for NOBODY: the reeve keeps his place and "
          "is given no order", locs.get(REEVE) == HOUSE_ROOM and not (order_engine._load(conn).get(REEVE))
          and not (s_e["detail"].get("cast")), str((locs.get(REEVE), s_e["detail"].get("cast"))))
    end_court()

    # the proceed GRACE of a town court is counted from the minute it opened (a lord who sits at 14:00 is
    # not told at once that everyone still walking in is 'absent'), not from the moot's 09:00
    set_abs(at(14, day=4))
    stage_the_hall()
    pend = mk_case("tcp_grace", "theft", BOB, accuser=ALICE, minted=at(0, day=4))
    locs[BOB] = HOUSE_ROOM          # the accused is in town, not yet in the Hall
    cv_g = m.town_court_convene(m.MootConvene())
    set_abs(at(14, 5, day=4))
    locs[BOB] = HOUSE_ROOM          # (the call's placement set him at the door: he is still on his way)
    waited, pr, trail = False, {}, []
    for _ in range(8):
        pr = m.moot_proceed()
        trail.append({k: v for k, v in pr.items() if k not in ("court", "narrations")}
                     | {"n": len(pr.get("narrations") or [])})
        if pr.get("waiting"):
            waited = True
            break
        if pr.get("awaiting_doom") or pr.get("error"):
            break
    check("F a town court sitting at 14:00 WAITS for the accused still walking in (grace from its opening)",
          cv_g.get("convened") is True and waited, str((cv_g.get("convened"), trail)))
    end_court()
    clear_cases()

    # =========================================================================== G
    print("\n--- G: the walk-up petitioners ---")
    clear_cases()
    end_court()
    real_h01 = de.h01
    de.h01 = lambda key: 0.01 if str(key).startswith("petition|") else real_h01(key)
    deeds.record(conn, "theft", STRANGER, victim_id=VERA, place_id=SID, minute=at(0, day=2) - 2 * 1440,
                 witnesses=[VERA], origin="play", deed_id="deed_tcp_vera_wronged")
    calls = []
    verdict = ["seek_player"]
    real_stage = ie._stage_arrival

    def fake_stage(c, ctx, decision, locations, player_id, events_out, room, cordial, now_min, ttl_s=None):
        calls.append({"cid": ctx["cid"], "fort": ctx.get("fort_id"), "decision": decision, "room": room})
        return verdict[0]

    ie._stage_arrival = fake_stage

    def reset_petitions():
        ms_ = matters.load_matters_state(conn)
        ms_["petitions"] = []
        # the earlier hearings left real grievances behind them (a perjury sworn at the bar): rest everyone but
        # Vera so the section is about her
        ms_["petition_rest"] = {c: D0 + 400 for c in (ALICE, BOB, WIT, FAR)}
        matters.save_matters_state(conn, ms_)
        matters.bump_epoch()
        tc._ROLLED.clear()
        del calls[:]

    try:
        reset_petitions()
        locs[pid] = HALL
        t0 = at(14, day=2)
        set_abs(t0)
        r0 = tc.pass_(conn, [], t0, locs)
        pets = petitions.open_petitions(conn)
        check("G in the Hall during the reeve's office hours the wronged soul of the town comes to him: staged once",
              r0 is True and len(calls) == 1 and len(pets) == 1 and pets[0]["cid"] == VERA
              and pets[0]["kind"] == "redress" and pets[0]["staged"] is True, str((r0, calls, pets)))
        check("G ...in person: no letter, the Hall is the room she is staged into, the town is the fort",
              not pets[0].get("letter") and calls[0]["room"] == HALL and calls[0]["fort"] == SID
              and calls[0]["decision"]["flags"]["petition"]["kind"] == "redress", str(calls))
        check("G ...her grievance is the deed on record (no invented one)", pets[0]["deed_id"] == "deed_tcp_vera_wronged"
              and pets[0]["target_cid"] == STRANGER)
        r1 = tc.pass_(conn, [], t0 + 1, locs)
        check("G the same window brings nobody else, and she is not staged twice", r1 is False and len(calls) == 1)
        # never at night, at the keep, in a sitting, a talk, a pastime, another lord's county
        reset_petitions()
        night = at(22, day=2)
        check("G never at night", tc.pass_(conn, [], night, locs) is False and not calls)
        locs[pid] = KEEP_ROOM
        check("G never when he is at the keep (the Hall is the place)", tc.pass_(conn, [], t0 + 400, locs) is False
              and not calls)
        locs[pid] = HALL
        real_cl = je._county_lord
        je._county_lord = lambda c, county: ("someone_else", "t_x", False, None)
        try:
            other = tc.pass_(conn, [], t0 + 800, locs)
        finally:
            je._county_lord = real_cl
        check("G never in another lord's county", other is False and not calls)
        reset_petitions()
        ps.set_formal(True, chair_id=REEVE, ev_id="ev_x", ends_abs=t0 + 100, seated=[], room_id=HALL,
                      mode=ps.MODE_COURT, judge_id=pid)
        try:
            busy = tc.pass_(conn, [], t0 + 1200, locs)
        finally:
            ps.set_formal(False)
        check("G never while a sitting is on", busy is False and not calls)
        # a petitioner who cannot reach him goes home
        reset_petitions()
        verdict[0] = "seek:knocked_bar"
        barred = tc.pass_(conn, [], t0 + 1600, locs)
        check("G a petitioner whose approach does not land is withdrawn, not left to lapse on a lord who never saw her",
              barred is False and len(calls) == 1 and not petitions.open_petitions(conn), str(calls))
        check("G ...and a soul who stood nowhere on the live map is not written to it as `None`",
              "tcp_vera" not in locs or locs["tcp_vera"] is not None, str(locs.get("tcp_vera", "absent")))
        # an APPEAL of a town soul is not the Hall's walk-up: never picked up, never withdrawn here
        reset_petitions()
        petitions.open_petition(conn, "appeal", VERA, D0 + 2, pid=pid, check=False)
        verdict[0] = "seek:knocked_bar"
        pp = tc.pass_(conn, [], t0 + 1700, locs)
        left = [p_["kind"] for p_ in petitions.open_petitions(conn)]
        check("G an appeal (or a khul' / concubine's leave) of a town soul is neither staged nor DROPPED by the "
              "Hall when the door bars her", pp is False and not calls and left == ["appeal"], str((pp, calls, left)))
        verdict[0] = "seek_player"
        # a court day widens the dice
        reset_petitions()
        de.h01 = lambda key: 0.4 if str(key).startswith("petition|") else real_h01(key)
        t1 = at(14, day=2)
        office = tc.pass_(conn, [], t1 + 2000, locs)
        check("G the office hours' own die (0.25) lets a 0.4 pass by", office is False and not calls)
        chk_c = tc.convene_check(conn, HALL, at(15, day=2))
        court_s = tc.open_sitting(conn, chk_c, at(15, day=2), locs)
        court = tc.pass_(conn, [], at(15, 1, day=2), locs)
        check("G ...while his court sits the dice are doubled (0.5): the same 0.4 brings her",
              court is True and len(calls) == 1 and calls[0]["cid"] == VERA, str((court, calls)))
        tc.rise(conn, court_s, at(15, 30, day=2), locations=locs, close_register=False, doom=False)
        # the thin never come: a thin soul with a grievance of her own is not in the pool
        pool = tc._pool(conn, hall)
        check("G the pool is the town's WRITTEN souls without the reeve (the thin do not petition)",
              VERA in pool and REEVE not in pool and THIN not in pool, str(pool))
    finally:
        ie._stage_arrival = real_stage
        de.h01 = real_h01

    # =========================================================================== H
    print("\n--- H: the castle's petitions and the keep's moot are as they were ---")
    reset_petitions()
    check("H petitions._candidates with no pool is the keep's own roll (the signature gained two defaults)",
          petitions._candidates.__defaults__ == (None, 1.0))
    check("H a keep petition still mints its letter (in_person defaults off)",
          petitions.open_petition.__kwdefaults__.get("in_person") is False)
    check("H the keep's moot has its own event type; a town court is a different one",
          ms.EVENT_TYPE == "moot_sitting" and tc.EVENT_TYPE == "town_court_sitting" != ms.EVENT_TYPE)
    # a NEW WORLD (tick_engine.configure with another connection) forgets the town side's per-process memos:
    # they cache one world's saved state (review 2026-11-12)
    import tick_engine as _te
    from db import punishments as _pun
    from db import public_justice as _pj
    from db import town_fair as _tf
    saved_te = (_te._conn, _te._ai_client, _te._get_locations)
    tc._ROLLED[("old", "court", 1)] = True
    tc._SWEPT["min"] = 10 ** 9
    tc._OFFERS["old"] = (0.0, 0, (1, 1))
    _tf._CAST[("old", 1)] = {"performers": [], "keeper": None}
    _tf.VISITING["old_stranger"] = {"sid": "old", "ord": 1, "node": {}}
    _pj._ACTIVE_MEMO[("old",)] = []
    epoch0 = _pj._EPOCH["n"]
    _pun._last_tick["min"] = 10 ** 9
    _te._conn = None
    try:
        _te.configure(conn, saved_te[1], saved_te[2])
    finally:
        _te._conn, _te._ai_client, _te._get_locations = saved_te
    check("H a new world clears the town court's, the fair's and the green's memos and the punishments' tick",
          not tc._ROLLED and tc._SWEPT["min"] < 0 and not tc._OFFERS and not _tf._CAST and not _tf.VISITING
          and not _pj._ACTIVE_MEMO and _pj._EPOCH["n"] > epoch0 and _pun._last_tick["min"] < 0,
          str((tc._ROLLED, tc._SWEPT, _tf.VISITING, _pun._last_tick)))
finally:
    m.ai_client, m._llama_answers = real_ai, real_ans
    m.fire_reckoning, m.close_scene_memories = real_reck, real_mem
    ps.set_formal(False)

print(f"\n{len(PASSED)} passed, {len(FAILED)} failed")
for f in FAILED:
    print("  FAILED: " + f)
sys.exit(1 if FAILED else 0)
