"""
shire_probe.py - THE SHIRE SITS (Crimes & Punishment C7), backend.

Run through the runner (it hands this probe a pristine world copy):
    backend/.venv/Scripts/python.exe backend/db/run_probes.py --probe shire_probe

Sections:
  A. the sheriff - one placeholder per county town, deterministic id, a second
     run makes nothing, no STRING NULL, a dead one is replaced, the stamped
     sheriff walks into the Town Hall when it is staffed, the doctors are
     registered WITHOUT a revision bump
  B. the gate - a shire convenes only with the lord in the county town's Town
     Hall, on a quarter day, between the hour and the rising, with a matter
     bound over to it
  C. the sitting - the EventNode, heard 3 / read the rest, the doomsmen (never
     a party, never the player), the cast (never the player), idempotent,
     the rising dooms what was not reached and sends the cast home
  D. the vote - keyed and deterministic, regard and kin move a doomsman, an
     even house clears, the lord's voice counts, a noble NPC may be hanged
  E. the lord - the rope only at his own hearing; never gaoled or banished by
     a vote; the arithmetic caps at outlawry
  F. the accusation - a pressed deed of the lord's sends him a sealed summons
     (once) and, from a household accuser, the word by mouth
  G. kin summoned - a household soul is away dawn to dusk on a sitting day (the
     shire's and the church's) and home after; walked out, never teleported
  H. the arithmetic shire - a matter the lord has a stake in is HELD for the
     sitting; N daily passes == one N-day jump
"""
import datetime
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))
os.environ.setdefault("SOVEREIGN_NO_LLM", "1")

import kuzu  # noqa: E402
from db import probe_fixtures  # noqa: E402
from db import world_paths  # noqa: E402
from db import justice_model as jm  # noqa: E402
from db import justice_engine as je  # noqa: E402
from db import moot_session as ms  # noqa: E402
from db import shire_session as ss  # noqa: E402
from db import clergy_gen  # noqa: E402
from db import deeds  # noqa: E402

PASS = 0
FAIL = 0


def check(label, ok, detail=""):
    global PASS, FAIL
    if ok:
        PASS += 1
        print(f"  ok    {label}")
    else:
        FAIL += 1
        print(f"  FAIL  {label}  {detail}")


def _rows(conn, q, p=None):
    res = conn.execute(q, p or {})
    out = []
    while res.has_next():
        out.append(res.get_next())
    return out


def _one(conn, q, p=None):
    r = _rows(conn, q, p)
    return r[0] if r else None


def _today_ord(conn):
    row = _one(conn, "MATCH (g:GameState) RETURN g.current_date")
    return row[0].toordinal() if row and row[0] else 389000


def _soul(conn, cid, gold=0, noble=False):
    conn.execute("MATCH (c:Character {id: $id}) DETACH DELETE c", {"id": cid})
    probe_fixtures.create_cypher(conn, "CREATE (c:Character {id: $id, name: $id, gold: $g})",
                 {"id": cid, "g": int(gold)})
    conn.execute("MATCH (c:Character {id: $id}) SET c.roles = ['Resident'], "
                 "c.is_noble = $n", {"id": cid, "n": bool(noble)})


def _put(conn, cid, loc_id):
    conn.execute("MATCH (c:Character {id: $c})-[e:LOCATED_IN]->"
                 "(:LocationNode) DELETE e", {"c": cid})
    conn.execute("MATCH (c:Character {id: $c}), (l:LocationNode {id: $l}) "
                 "CREATE (c)-[:LOCATED_IN]->(l)", {"c": cid, "l": loc_id})


def _edge(conn, table, a, b, score=None):
    if score is None:
        conn.execute(f"MATCH (x:Character {{id: $a}}), (y:Character {{id: $b}}) "
                     f"CREATE (x)-[:{table}]->(y)", {"a": a, "b": b})
    else:
        conn.execute(f"MATCH (x:Character {{id: $a}}), (y:Character {{id: $b}}) "
                     f"CREATE (x)-[:{table} {{score: $s}}]->(y)",
                     {"a": a, "b": b, "s": int(score)})


def _node(conn, nid, name, typ, blob=None):
    conn.execute(
        "CREATE (b:LocationNode {id: $id, name: $name, type: $type, "
        "x: 0.0, y: 0.0, elevation: 0.0, local_x: 0.0, local_y: 0.0, "
        "width: 20.0, height: 20.0, z_level: 0, polygon: '', footprint: '', "
        "blob: $blob, visual_buildings: '', visual_roads: ''})",
        {"id": nid, "name": name, "type": typ,
         "blob": json.dumps(blob or {})})


def _contain(conn, a, b):
    conn.execute("MATCH (s:LocationNode {id: $s}), (b:LocationNode {id: $b}) "
                 "CREATE (s)-[:CONTAINS]->(b)", {"s": a, "b": b})


def _connect(conn, a, b):
    conn.execute("MATCH (a:LocationNode {id: $a}), (b:LocationNode {id: $b}) "
                 "CREATE (a)-[:CONNECTS_TO {locked: false, lock_dc: 0, "
                 "path: '', kind: 'normal'}]->(b)", {"a": a, "b": b})


def _player_id(conn):
    r = _one(conn, "MATCH (p:Character) WHERE 'Player' IN p.roles "
                   "RETURN p.id ORDER BY p.id")
    return r[0] if r else None


def _string_cols(conn):
    return [r[1] for r in _rows(conn, "CALL TABLE_INFO('Character') RETURN *")
            if r[2] == "STRING"]


def _null_cols(conn, cid, cols):
    row = _one(conn, "MATCH (c:Character {id: $id}) RETURN "
               + ", ".join(f"c.{c}" for c in cols), {"id": cid})
    return {c for c, v in zip(cols, row) if v is None} if row else set(cols)


def _loc(conn, cid):
    r = _one(conn, "MATCH (c:Character {id: $id})-[:LOCATED_IN]->"
                   "(l:LocationNode) RETURN l.id ORDER BY l.id", {"id": cid})
    return r[0] if r else None


def _shire_case(conn, key, crime, accused, county, accuser="", victim="",
                minted=0, detail=None):
    conn.execute("MATCH (k:CaseNode {id: $id}) DELETE k",
                 {"id": f"case_{key}"})
    cid = je.mint_case(conn, key, crime, accused_id=accused,
                       accuser_id=accuser, victim_id=victim,
                       county_id=county, minted_minute=minted, court="shire",
                       state="grievance", detail=detail or {})
    je._set_case(conn, cid, state="bound_over")
    return je.case_of(conn, cid)


def _foul_key(prefix):
    """A case key whose hot iron betrays even the pious (h01 >= 0.9 beats the
    ordeal's 0.85 ceiling) - so an arithmetic trial of it is certain guilt."""
    for k in range(5000):
        if je.h01(f"case_{prefix}_{k}|ordeal") >= 0.9:
            return f"{prefix}_{k}"
    raise AssertionError("no foul key found")


def _clear_shire(conn, county):
    conn.execute("MATCH (k:CaseNode) WHERE k.court = 'shire' "
                 "AND k.county_id = $c DELETE k", {"c": county})


class Pin:
    """Hold the shire's keyed dice still: every vote key reads `value`, or the
    `by_key` rule's answer (key -> value | None to fall through to the real
    die)."""
    def __init__(self, value=None, by_key=None):
        self.value, self.by_key = value, by_key

    def __enter__(self):
        self._orig = ss.h01
        real = self._orig

        def fake(key):
            if self.by_key:
                v = self.by_key(key)
                if v is not None:
                    return v
            return real(key) if self.value is None else self.value
        ss.h01 = fake
        return self

    def __exit__(self, *a):
        ss.h01 = self._orig


class KillLog:
    """Stand in for the one kill gate and record who was put to death."""
    def __init__(self):
        self.calls = []

    def __enter__(self):
        from db import death_engine
        self._de = death_engine
        self._orig = death_engine.kill

        def fake(conn, cid, cause, **kw):
            self.calls.append((cid, cause))
            return {"dead": cid, "player_death": False}
        death_engine.kill = fake
        return self

    def __exit__(self, *a):
        self._de.kill = self._orig


# ---------------------------------------------------------------------------
# fixture: the county town's Town Hall (a structure with a door and a hall)
# ---------------------------------------------------------------------------

def _fixture(conn):
    """(pid, county, hall dict, gate room, hall room) - a Town Hall built in
    the first county with a town: a gate room (a threshold - it opens on the
    town) and the hall beyond it. Its ids sort FIRST so hall_of finds it."""
    pid = _player_id(conn)
    county = None
    for (cid,) in _rows(conn, "MATCH (c:LocationNode) WHERE c.type = 'County' "
                              "RETURN c.id ORDER BY c.id"):
        if clergy_gen._county_town(conn, cid):
            county = cid
            break
    if not county:
        return pid, None, None, None, None
    sid, _name, kind = clergy_gen._county_town(conn, county)
    sub = "City Hall" if kind == "City" else "Town Hall"
    hid = f"aaa_probe_shire_hall_{county}"
    gate, room = f"aaa_probe_shire_gate_{county}", f"aaa_probe_shire_room_{county}"
    _node(conn, hid, "Probe Town Hall", "Structure",
          {"charter_subcategory": sub})
    _contain(conn, sid, hid)
    _node(conn, gate, "Hall Door", "Room")
    _node(conn, room, "The Moot Floor", "Room")
    _contain(conn, hid, gate)
    _contain(conn, hid, room)
    _connect(conn, gate, sid)          # the door opens on the town: threshold
    _connect(conn, gate, room)
    return pid, county, ss.hall_of(conn, county), gate, room


# ---------------------------------------------------------------------------
# A. the sheriff
# ---------------------------------------------------------------------------

def section_a(conn, county, hall):
    print("\nA. the sheriff")
    from db import world_doctors as wd
    sid, _n, _k = clergy_gen._county_town(conn, county)
    check("the Town Hall fixture is the county's hall",
          hall and hall["structure_id"].startswith("aaa_probe_shire_hall_"),
          str(hall))
    ss.ensure_sheriffs(conn)
    again = ss.ensure_sheriffs(conn)
    check("a second run stamps nothing (idempotent)", again == 0, str(again))
    counties = [r[0] for r in _rows(
        conn, "MATCH (c:LocationNode) WHERE c.type = 'County' "
              "RETURN c.id ORDER BY c.id") if clergy_gen._county_town(conn, r[0])]
    missing = [c for c in counties if not ss.sheriff_of(conn, c, create=False)]
    check("every county with a town has a sheriff", not missing,
          str(missing[:3]))
    sh = ss.sheriff_of(conn, county, create=False)
    check("his id is deterministic (the in-play shape ch_<crc32>)",
          sh == clergy_gen._cid("sheriff", county), f"{sh}")
    row = _one(conn, "MATCH (c:Character {id: $id}) RETURN c.roles, "
                     "coalesce(c.is_noble, false), c.gender", {"id": sh})
    check("he is a placeholder officer: Resident + Sheriff, not noble",
          row and "Sheriff" in row[0] and "Resident" in row[0]
          and not row[1] and row[2] == "Male", str(row))
    check("he stands in the county town (the settlement while the hall is "
          "unstaffed)", _loc(conn, sh) == sid, f"{_loc(conn, sh)} vs {sid}")
    # Kuzu law 10: no STRING column NULL that a comparable placeholder fills
    from db.placeholder_generator import generate_dob, insert_placeholder_char
    cols = _string_cols(conn)
    today = _one(conn, "MATCH (g:GameState) RETURN g.current_date")[0]
    insert_placeholder_char(conn, "ch_probe_shire_ref", "Ref Probe",
                            generate_dob(40, today), "Male",
                            roles=["Resident", "Sheriff"])
    ref_null = _null_cols(conn, "ch_probe_shire_ref", cols)
    check("no STRING column NULL beyond what a plain placeholder leaves",
          _null_cols(conn, sh, cols) <= ref_null,
          str(_null_cols(conn, sh, cols) - ref_null))
    # the stamped sheriff walks into the Town Hall when it is staffed
    seated = ss.seat_stamped(conn, hall["structure_id"], hall["subcategory"])
    check("staffing the Town Hall seats the stamped sheriff in it",
          seated == ["Sheriff"] and _loc(conn, sh) == hall["structure_id"],
          f"{seated} {_loc(conn, sh)}")
    check("...and seating him again is a no-op",
          ss.seat_stamped(conn, hall["structure_id"],
                          hall["subcategory"]) == ["Sheriff"])
    check("a Church is not his hall",
          ss.seat_stamped(conn, hall["structure_id"], "Church") == [])
    # a dead sheriff is replaced by the next id, once
    conn.execute("MATCH (c:Character {id: $id}) SET c.is_dead = true",
                 {"id": sh})
    new = ss.sheriff_of(conn, county)
    check("a dead sheriff is replaced (the next id, a Sheriff)",
          new and new != sh
          and new == clergy_gen._cid("sheriff", county, 1)
          and "Sheriff" in _one(conn, "MATCH (c:Character {id: $id}) "
                                      "RETURN c.roles", {"id": new})[0],
          f"{sh} -> {new}")
    check("...and asking again finds the successor, minting nothing",
          ss.sheriff_of(conn, county) == new and ss.ensure_sheriffs(conn) == 0)
    # the doctors: registered, and NO revision bump
    check("the birth doctor 'sheriffs' is registered after the clergy",
          "sheriffs" in wd.names(wd.BIRTH)
          and wd.names(wd.BIRTH).index("sheriffs")
          > wd.names(wd.BIRTH).index("clergy"))
    mig = [d for d in wd.REGISTRY if d.name == "sheriffs-backfill"]
    # The backfill rode revision 6; later epics bump WORLD_REVISION past it
    # (military options took 7), so the check is its own revision, not the
    # world's current one.
    check("the backfill is a migration at revision 6 (its own, not the world's)",
          len(mig) == 1 and mig[0].revision == 6 and wd.WORLD_REVISION >= 6,
          f"{[(d.name, d.revision) for d in mig]} rev={wd.WORLD_REVISION}")
    return new


# ---------------------------------------------------------------------------
# B. the gate
# ---------------------------------------------------------------------------

def section_b(conn, pid, county, hall, gate, room):
    print("\nB. the gate - when the shire may be convened")
    today = _today_ord(conn)
    q_day = next(d for d in range(today + 2, today + 500)
                 if jm.is_shire_day(d))
    plain = q_day + 1
    while jm.is_shire_day(plain):
        plain += 1
    opens, ends = ss.sitting_window(q_day)
    check("the shire sits at ten for four hours",
          opens == q_day * 1440 + 600 and ends - opens == 240)
    hall_now = ss.hall_at_room(conn, room)
    check("a room of the county town's Town Hall IS the hall",
          hall_now and hall_now["county_id"] == county
          and hall_now["structure_id"] == hall["structure_id"], str(hall_now))
    other = _one(conn, "MATCH (r:LocationNode) WHERE r.type = 'Room' "
                       "AND NOT r.id STARTS WITH 'aaa_probe' "
                       "RETURN r.id ORDER BY r.id")
    check("a room of any other building is not",
          not other or ss.hall_at_room(conn, other[0]) is None)
    check("the town square is not a room of it either",
          ss.hall_at_room(conn, hall["settlement_id"]) is None)
    _clear_shire(conn, county)
    _soul(conn, "probe_sh_b_acc", gold=100, noble=True)
    _soul(conn, "probe_sh_b_wit", gold=0)
    r0 = ss.convene_check(conn, room, opens + 5)
    check("nothing bound over, no shire", not r0["ok"]
          and "Nothing" in r0["reason"], str(r0))
    _shire_case(conn, "sh_b1", "theft", "probe_sh_b_acc", county,
                accuser="probe_sh_b_wit", minted=(q_day - 5) * 1440)
    ok = ss.convene_check(conn, room, opens + 5)
    check("with the lord in the Town Hall, a quarter day, the hour come and a "
          "matter bound over: it convenes", ok["ok"]
          and ok["d_ord"] == q_day and len(ok["cases"]) == 1, str(ok)[:200])
    check("not before the hour",
          not ss.convene_check(conn, room, opens - 30)["ok"])
    check("not after it has risen",
          not ss.convene_check(conn, room, ends + 1)["ok"])
    check("not on a day that is no quarter day",
          not ss.convene_check(conn, room, plain * 1440 + 11 * 60)["ok"])
    check("not from a room that is not the Town Hall",
          not other or not ss.convene_check(conn, other[0], opens + 5)["ok"])
    check("not from nowhere", not ss.convene_check(conn, None, opens + 5)["ok"])
    # the room offer
    off = ss.offer_for(conn, room, opens - 30)
    check("the room offers the shire from an hour before: 'gathers'",
          off and not off["open"] and off["heard"] == 1
          and off["ev_id"] == ss.event_id(county, q_day), str(off))
    off2 = ss.offer_for(conn, room, opens + 5)
    check("...and 'sits' once the hour has come", off2 and off2["open"])
    check("no offer on an ordinary day",
          ss.offer_for(conn, room, plain * 1440 + 11 * 60) is None)
    check("no offer once it has risen", ss.offer_for(conn, room, ends + 1) is None)
    conn.execute("MATCH (k:CaseNode {id: 'case_sh_b1'}) DELETE k")
    return q_day


# ---------------------------------------------------------------------------
# C. the sitting
# ---------------------------------------------------------------------------

def section_c(conn, pid, county, hall, gate, room, q_day):
    print("\nC. the sitting")
    opens, ends = ss.sitting_window(q_day)
    now = opens + 10
    _clear_shire(conn, county)
    names = ["acc", "acc2", "acc3", "acc4", "acp", "wit", "d1", "d2", "d3",
             "far"]
    for n in names:
        _soul(conn, f"probe_sh_c_{n}", gold=300, noble=n.startswith(("acc", "d", "far")))
    sid = hall["settlement_id"]
    for n in ("d1", "d2", "d3"):
        _put(conn, f"probe_sh_c_{n}", sid)          # in the county town
    # a noble of ANOTHER county is never a doomsman
    foreign = _one(conn, "MATCH (c:LocationNode) WHERE c.type = 'County' "
                         "AND c.id <> $c RETURN c.id ORDER BY c.id",
                   {"c": county})
    if foreign:
        town = clergy_gen._county_town(conn, foreign[0])
        if town:
            _put(conn, "probe_sh_c_far", town[0])
    for i, (acc, crime) in enumerate((("acc", "murder"), ("acc2", "theft"),
                                      ("acc3", "assault"),
                                      ("acc4", "trespass"))):
        _shire_case(conn, f"sh_c{i}", crime, f"probe_sh_c_{acc}", county,
                    accuser="probe_sh_c_acp", minted=(q_day - 9 + i) * 1440)
    chk = ss.convene_check(conn, room, now)
    check("four matters on the docket, the gravest first",
          chk["ok"] and [c["crime"] for c in chk["cases"]][0] == "murder"
          and len(chk["cases"]) == 4, str([c["crime"] for c in chk["cases"]]))
    heard, read = ss.split_docket(chk["cases"])
    check("three are heard before the doomsmen, the rest read out",
          len(heard) == 3 and len(read) == 1
          and read[0]["crime"] == "trespass", str([c["crime"] for c in read]))
    locations = {pid: room}
    sit = ss.open_sitting(conn, chk, now, room, "The Moot Floor",
                          locations=locations)
    det = sit["detail"]
    check("the sitting is an EventNode, scheduled, at the Town Hall",
          sit["id"] == ss.event_id(county, q_day)
          and sit["state"] == "scheduled" and sit["room_id"] == room
          and sit["abs_minute"] == opens
          and sit["ends_abs"] == ends, str(sit)[:240])
    check("the sheriff chairs it", det["chair_id"] == ss.sheriff_of(
        conn, county, create=False) and det["chair_id"], str(det)[:200])
    check("3 heard, 1 read; flagged a shire",
          len(det["heard"]) == 3 and len(det["read"]) == 1
          and det["flags"] == {"shire": True})
    parties = {"probe_sh_c_acc", "probe_sh_c_acc2", "probe_sh_c_acc3",
               "probe_sh_c_acp"}
    pool = det["doomsmen"]
    check("the doomsmen are the county's nobles in the town: d1 d2 d3 sit",
          {"probe_sh_c_d1", "probe_sh_c_d2", "probe_sh_c_d3"} <= set(pool),
          str(pool))
    check("...never a party, never the sheriff, never the player",
          not (set(pool) & parties) and det["chair_id"] not in pool
          and pid not in pool)
    check("...never a noble of another county",
          "probe_sh_c_far" not in pool)
    cast = det["cast"]
    check("the cast: the sheriff, the doomsmen, the accused, the accuser; "
          "never the lord",
          det["chair_id"] in cast and "probe_sh_c_d1" in cast
          and "probe_sh_c_acc" in cast and "probe_sh_c_acp" in cast
          and pid not in cast, str(cast))
    check("the doomsmen's count is capped",
          len(ss.doomsmen_of(conn, hall, parties, locations))
          <= jm.DOOMSMEN_CAP)
    check("a doomsman for ONE matter is never its party",
          "probe_sh_c_acc" not in ss.doomsmen_for_case(conn, sit, heard[0])
          and len(ss.doomsmen_for_case(conn, sit, heard[0]))
          <= jm.DOOMSMEN_CAP)
    check("the outsiders were set down at the door - a KEPT placement, "
          "recorded", set(det["outsiders"]) <= set(cast)
          and all(locations.get(c) in (gate, room, None)
                  for c in det["outsiders"]), str(det["outsiders"]))
    n_ev = _one(conn, "MATCH (e:EventNode {type: 'shire_sitting'}) "
                      "WHERE e.id = $id RETURN count(e)", {"id": sit["id"]})
    again = ss.open_sitting(conn, ss.convene_check(conn, room, now + 5),
                            now + 5, room, "The Moot Floor",
                            locations=locations)
    n_ev2 = _one(conn, "MATCH (e:EventNode {type: 'shire_sitting'}) "
                       "WHERE e.id = $id RETURN count(e)", {"id": sit["id"]})
    check("opening it again finds the same sitting (idempotent)",
          again["id"] == sit["id"] and int(n_ev[0]) == int(n_ev2[0]) == 1
          and again["detail"]["heard"] == det["heard"])
    # the lesser matters are read out and doomed by the sheriff's iron
    read_out = ss.read_out(conn, ss.sitting_of(conn, sit["id"]), [])
    kase = je.case_of(conn, read[0]["id"])
    check("the read matter is doomed by the iron (arithmetic), once",
          kase["state"] in ("settled", "moot") and len(read_out) == 1
          and read_out[0]["kind"], f"{kase['state']} {read_out}")
    # the rising
    rose = ss.rise(conn, ss.sitting_of(conn, sit["id"]), now + 30,
                   locations=locations, events=[], close_register=False)
    after = ss.sitting_of(conn, sit["id"])
    check("the rising closes the sitting",
          after["state"] == "resolved"
          and after["detail"].get("resolution", {}).get("account"),
          str(after["detail"].get("resolution")))
    check("...dooms every heard matter the doomsmen did not reach",
          len(rose["doomed"]) == 3 and all(
              je.case_of(conn, c)["state"] in ("settled", "moot")
              for c in det["heard"]), str(rose))
    check("...and sends the outsiders home (off the map again)",
          all(c not in locations for c, h in det["outsiders"].items()
              if not h), str({c: locations.get(c) for c in det["outsiders"]}))
    check("a risen shire cannot be convened again",
          not ss.convene_check(conn, room, now + 40)["ok"])
    _clear_shire(conn, county)


# ---------------------------------------------------------------------------
# D. the vote
# ---------------------------------------------------------------------------

def section_d(conn, pid, county):
    print("\nD. the doomsmen's vote")
    for n in ("a", "b", "v", "d1", "d2", "d3", "kinr"):
        _soul(conn, f"probe_sh_d_{n}", gold=500,
              noble=n in ("a", "d1", "d2", "d3"))
    doomsmen = [f"probe_sh_d_d{i}" for i in (1, 2, 3)]
    case = _shire_case(conn, "sh_d1", "theft", "probe_sh_d_a", county,
                       accuser="probe_sh_d_b", victim="probe_sh_d_v",
                       minted=1440 * 300)
    real = ss.tally(conn, case, doomsmen)
    real2 = ss.tally(conn, case, doomsmen)
    check("the vote is KEYED: the same house, the same hands, twice",
          real["voters"] == real2["voters"]
          and real["verdict"] == real2["verdict"]
          and real["doom"] == real2["doom"], str(real)[:200])
    check("the noble-weighted oaths and the eyewitnesses are the moot's own "
          "(one reader: justice_engine.proof_of)",
          real["sworn"] == real2["sworn"]
          and (real["sworn"], real["weight"], real["seen"])
          == tuple(je.proof_of(conn, case)))
    proof0 = je.proof_of(conn, case)
    with Pin(0.0):
        t_clear = ss.tally(conn, case, doomsmen)
    with Pin(0.99999):
        t_guilty = ss.tally(conn, case, doomsmen)
    check("every roll under the die: the house clears (3-0)",
          t_clear["verdict"] == "clear" and t_clear["clear"] == 3
          and t_clear["doom"] is None, str(t_clear)[:200])
    check("every roll over it: the house finds against (3-0), and picks the "
          "gravest doom its menu allows (a theft: banishment)",
          t_guilty["verdict"] == "guilty" and t_guilty["guilty"] == 3
          and t_guilty["doom"] == "banish"
          and t_guilty["options"] == ["fine", "gaol", "banish"],
          str(t_guilty)[:240])

    def d1_clears(k):
        return 0.0 if k.endswith("|clear|probe_sh_d_d1") else 0.99999
    with Pin(by_key=d1_clears):
        t_split = ss.tally(conn, case, doomsmen[:2])
    check("an EVEN house clears: the doubt is the accused's",
          t_split["clear"] == 1 and t_split["guilty"] == 1
          and t_split["verdict"] == "clear", str(t_split)[:200])
    with Pin(by_key=d1_clears):
        t_player = ss.tally(conn, case, doomsmen[:2], player_vote="gaol")
    check("the lord's voice counts: his 'find against' tips the even house",
          t_player["guilty"] == 2 and t_player["clear"] == 1
          and t_player["verdict"] == "guilty" and t_player["doom"] == "gaol",
          str(t_player)[:240])
    with Pin(by_key=d1_clears):
        t_pc = ss.tally(conn, case, doomsmen[:2], player_vote="clear")
    check("...and his 'clear' carries it the other way",
          t_pc["verdict"] == "clear" and t_pc["clear"] == 2)
    with Pin(by_key=d1_clears):
        t_ab = ss.tally(conn, case, doomsmen[:2], player_vote=None)
    check("an abstention adds no voice", len(t_ab["voters"]) == 2)
    check("a vote for a doom the law does not allow him is no vote",
          len(ss.tally(conn, case, doomsmen[:2],
                       player_vote="hang")["voters"]) == 2)
    # regard and kin move a doomsman
    _edge(conn, "OPINION_OF", "probe_sh_d_d1", "probe_sh_d_a", 100)
    _edge(conn, "OPINION_OF", "probe_sh_d_d2", "probe_sh_d_a", -100)
    t_reg = ss.tally(conn, case, doomsmen, proof=proof0)
    p = {x["cid"]: x["p_clear"] for x in t_reg["voters"]}
    check("a doomsman's REGARD of the accused moves his chance of clearing",
          p["probe_sh_d_d1"] > p["probe_sh_d_d3"] > p["probe_sh_d_d2"],
          str(p))
    _edge(conn, "IS_PARENT_OF", "probe_sh_d_d3", "probe_sh_d_a")
    t_kin = ss.tally(conn, case, doomsmen, proof=proof0)   # same proof
    p_kin = {x["cid"]: x["p_clear"] for x in t_kin["voters"]}
    check("...and so does his KIN in the dock (+%.2f)" % ss.KIN_CLEAR_BONUS,
          abs(p_kin["probe_sh_d_d3"] - p["probe_sh_d_d3"]
              - ss.KIN_CLEAR_BONUS) < 0.002, f"{p['probe_sh_d_d3']} -> "
          f"{p_kin['probe_sh_d_d3']}")
    # pronounce: clear
    with Pin(0.0):
        res = ss.pronounce(conn, "case_sh_d1", 300, [], doomsmen)
    k = je.case_of(conn, "case_sh_d1")
    check("the sheriff pronounces a clearing: settled, 'acquitted' by the "
          "shire", res["ok"] and res["verdict"] == "clear"
          and k["state"] == "settled"
          and k["detail_obj"]["doom"]["kind"] == "acquitted"
          and k["detail_obj"]["doom"]["by"] == "shire", str(k["detail_obj"])[:240])
    check("...the vote is written on the case",
          k["detail_obj"]["shire"]["clear"] == 3)
    check("...and a doom is given once",
          not ss.pronounce(conn, "case_sh_d1", 300, [], doomsmen)["ok"])
    # pronounce: a gaol (apply_doom accepts the shire's bound-over matter)
    case2 = _shire_case(conn, "sh_d2", "theft", "probe_sh_d_a", county,
                        accuser="probe_sh_d_b", minted=1440 * 300)
    with Pin(by_key=lambda k: (0.99999 if "|clear|" in k else 0.0)):
        # first option on the doom roll: the fine
        res = ss.pronounce(conn, case2["id"], 300, [], doomsmen)
    k2 = je.case_of(conn, "case_sh_d2")
    check("a fine is the class's own price (bot and wite), by the shire",
          res["ok"] and res["doom"] == "fine" and k2["state"] == "settled"
          and k2["detail_obj"]["doom"]["by"] == "shire"
          and k2["detail_obj"]["doom"]["kind"] == "guilty", str(res)[:240])
    # an accused NO doomsman has an opinion of: the menu weighs 4 : 2 : 1, so
    # a doom roll of 0.7 (r = 4.9 of 7) lands on the second option, the cell
    _soul(conn, "probe_sh_d_a2", gold=500, noble=True)
    case3 = _shire_case(conn, "sh_d3", "theft", "probe_sh_d_a2", county,
                        accuser="probe_sh_d_b", minted=1440 * 300)
    with Pin(by_key=lambda k: (0.99999 if "|clear|" in k else 0.7)):
        res = ss.pronounce(conn, case3["id"], 300, [], doomsmen)
    k3 = je.case_of(conn, "case_sh_d3")
    check("a gaol doom lands through apply_doom on a BOUND-OVER matter",
          res["ok"] and res["doom"] == "gaol" and k3["state"] == "settled"
          and k3["detail_obj"]["doom"]["kind"] == "gaol"
          and int(k3["detail_obj"]["doom"]["days"]) >= 3, str(res)[:240])
    row = _one(conn, "MATCH (c:Character {id: 'probe_sh_d_a2'}) "
                     "RETURN coalesce(c.gaoled_until_day, 0)")
    check("...the cell holds him", int(row[0]) > 300)
    conn.execute("MATCH (c:Character {id: 'probe_sh_d_a2'}) "
                 "SET c.gaoled_until_day = 0")
    # a noble NPC hanged by a shire for a capital wrong
    case4 = _shire_case(conn, "sh_d4", "murder", "probe_sh_d_a", county,
                        accuser="probe_sh_d_b", victim="probe_sh_d_v",
                        minted=1440 * 300)
    check("a murder's menu: the price, the cell, the wolf's head, the rope - "
          "no banishment (a slaying is answered in blood)",
          ss.doom_options(conn, case4) == ["fine", "gaol", "outlaw", "hang"],
          str(ss.doom_options(conn, case4)))
    # Living Towns P6: the shire's rope is a PUBLIC hanging at the next dawn on the county
    # town's green (punishments.condemn), done then through the one kill gate
    from db import punishments as pun
    with KillLog() as kl, Pin(0.99999):
        res = ss.pronounce(conn, case4["id"], 300, [], doomsmen)
        held = list(kl.calls)
        k4c = je.case_of(conn, "case_sh_d4")
        ex = (k4c["detail_obj"].get("execution") or {})
        if ex.get("dawn"):
            pun.fire_due_executions(conn, int(ex["dawn"]), blocked=set(), locations=None)
    k4 = je.case_of(conn, "case_sh_d4")
    check("the shire HANGS a noble NPC for murder: condemned for the dawn on the green, "
          "then through the one kill gate",
          res["ok"] and res["doom"] == "hang" and held == []
          and k4c["detail_obj"]["doom"]["kind"] == "condemned"
          and kl.calls == [("probe_sh_d_a", "execution")]
          and k4["detail_obj"]["doom"]["kind"] == "executed"
          and k4["detail_obj"]["doom"]["by"] == "shire", f"{res} {kl.calls} {ex}")
    check("...and the court that heard it knows the deed (read out: 'moot')",
          any(via == "moot" for _c, via, _p in deeds.knowers(
              conn, je._deed_id_of(conn, k4))), "")
    # AFK-1129 rev1: the shire's rope on the green is on the public record (court:shire), and an
    # AI-only sitting (the lord not there) teaches no one that record
    j4 = deeds.get(conn, "deed_judgement_case_sh_d4") or {}
    check("the shire's condemned rope mints its judgement deed (court:shire)",
          "court:shire" in (j4.get("facts") or ()), str(j4.get("facts")))
    j3 = deeds.get(conn, "deed_judgement_case_sh_d3") or {}
    check("...a gaol from the shire too, taught to no one (the lord did not sit)",
          "court:shire" in (j3.get("facts") or ())
          and not deeds.knowers(conn, "deed_judgement_case_sh_d3"), str(j3.get("facts")))
    check("a trespass has no rope on its menu",
          "hang" not in ss.doom_options(
              conn, _shire_case(conn, "sh_d5", "trespass", "probe_sh_d_a",
                                county)))
    check("a wrong against a child has no price - the cell, the rope",
          "fine" not in ss.doom_options(
              conn, _shire_case(conn, "sh_d6", "child_wrong", "probe_sh_d_a",
                                county)))
    _clear_shire(conn, county)


# ---------------------------------------------------------------------------
# E. the lord
# ---------------------------------------------------------------------------

def section_e(conn, pid, county):
    print("\nE. the lord at the shire - the C0 rule")
    for n in ("b", "d1", "d2", "d3"):
        _soul(conn, f"probe_sh_e_{n}", gold=500, noble=n != "b")
    doomsmen = [f"probe_sh_e_d{i}" for i in (1, 2, 3)]
    c1 = _shire_case(conn, "sh_e1", "murder", pid, county,
                     accuser="probe_sh_e_b", victim="probe_sh_e_b",
                     minted=1440 * 300)
    check("the lord, absent, has neither the rope, the cell nor banishment on "
          "his menu: the price, or the wolf's head",
          ss.doom_options(conn, c1, attended=False) == ["fine", "outlaw"],
          str(ss.doom_options(conn, c1, attended=False)))
    check("present at his own hearing the rope is on it - still no cell, no "
          "banishment",
          ss.doom_options(conn, c1, attended=True)
          == ["fine", "outlaw", "hang"],
          str(ss.doom_options(conn, c1, attended=True)))
    check("as the accused he casts no voice", len(ss.tally(
        conn, c1, doomsmen, player_vote="clear")["voters"]) == 3)
    check("the lord is a doomsman unless he is a party",
          ss.player_role(conn, c1, pid) == "accused"
          and ss.player_role(conn, je.case_of(conn, _shire_case(
              conn, "sh_e0", "theft", "probe_sh_e_d1", county,
              accuser="probe_sh_e_b")["id"]), pid) == "doomsman"
          and ss.player_role(conn, {"accused_id": "x", "accuser_id": pid},
                             pid) == "accuser")
    with KillLog() as kl, Pin(0.99999):
        res = ss.pronounce(conn, c1["id"], 300, [], doomsmen,
                           player_present=False)
    k = je.case_of(conn, c1["id"])
    prow = _one(conn, "MATCH (c:Character {id: $id}) "
                      "RETURN coalesce(c.outlawed, false)", {"id": pid})
    check("a shire he did NOT attend caps at outlawry: the wolf's head, the "
          "kill gate never called", res["ok"] and res["doom"] == "outlaw"
          and not kl.calls and k["detail_obj"]["doom"]["kind"] == "outlawed"
          and bool(prow[0]), f"{res} {kl.calls}")
    conn.execute("MATCH (c:Character {id: $id}) SET c.outlawed = false, "
                 "c.outlawed_day = 0", {"id": pid})
    c2 = _shire_case(conn, "sh_e2", "murder", pid, county,
                     accuser="probe_sh_e_b", victim="probe_sh_e_b",
                     minted=1440 * 300)
    with KillLog() as kl, Pin(0.99999):
        res = ss.pronounce(conn, c2["id"], 300, [], doomsmen,
                           player_present=True)
    k2 = je.case_of(conn, c2["id"])
    check("present at his own hearing the doomsmen MAY hang him: the case "
          "carries 'attended' and the one kill gate is called with the lord",
          res["ok"] and res["doom"] == "hang" and kl.calls == [(pid,
                                                                "execution")]
          and k2["detail_obj"].get("attended") is True
          and k2["detail_obj"]["doom"]["kind"] == "executed", f"{res} "
          f"{kl.calls}")
    # AFK-1129 rev1: he sat there, so he holds the doom's public record (his dossier's "On record")
    check("...and the lord who sat holds the shire's judgement on himself",
          any(c == pid for c, _v, _p in deeds.knowers(conn, "deed_judgement_" + c2["id"])),
          str(deeds.knowers(conn, "deed_judgement_" + c2["id"])))
    # the arithmetic: a red-hand murderer who refused the price
    c3 = _shire_case(conn, _foul_key("sh_e3"), "murder", pid, county,
                     accuser="probe_sh_e_b", victim="probe_sh_e_b",
                     minted=1440 * 300,
                     detail={"identified": True, "wergild_denied": True})
    shire_day = next(d for d in range(_today_ord(conn) + 3,
                                      _today_ord(conn) + 600)
                     if jm.is_shire_day(d))
    with KillLog() as kl:
        je._shire_pass(conn, shire_day, [])
    k3 = je.case_of(conn, c3["id"])
    # Epic A (The Heir): succession exists, so the C0 cap is lifted - a court
    # the lord did not attend may hang him; his death passes play to his heir.
    check("the ARITHMETIC shire may hang the lord (Epic A: his death passes "
          "play to the heir): the one kill gate is called with him",
          kl.calls == [(pid, "execution")]
          and k3["detail_obj"]["doom"]["kind"] == "executed"
          and "attended" not in k3["detail_obj"], f"{kl.calls} "
          f"{k3['detail_obj'].get('doom')}")
    conn.execute("MATCH (c:Character {id: $id}) SET c.outlawed = false, "
                 "c.outlawed_day = 0", {"id": pid})
    # a lord's wrong that has a price: the vote can only fine or outlaw him
    c4 = _shire_case(conn, "sh_e4", "theft", pid, county,
                     accuser="probe_sh_e_b", minted=1440 * 300)
    check("a theft: the lord may only be fined by a vote (no cell, no "
          "banishment, no rope, no wolf's head)",
          ss.doom_options(conn, c4, attended=True) == ["fine"])
    _clear_shire(conn, county)


# ---------------------------------------------------------------------------
# F. the accusation of the lord
# ---------------------------------------------------------------------------

def section_f(conn, pid, county, hall):
    print("\nF. the accusation of the lord - the summons and the word")
    from db import word
    seat = word.seat_of(conn, pid)
    ploc = _loc(conn, pid)
    _soul(conn, "probe_sh_f_stranger", noble=False)
    _soul(conn, "probe_sh_f_kin", noble=False)
    _soul(conn, "probe_sh_f_victim", noble=False)
    _put(conn, "probe_sh_f_stranger", hall["settlement_id"])
    _put(conn, "probe_sh_f_kin", ploc)
    check("the household accuser is of his household; the stranger is not",
          ss._household_member(conn, "probe_sh_f_kin", seat)
          and not ss._household_member(conn, "probe_sh_f_stranger", seat),
          f"seat={seat} ploc={ploc}")

    def mint(tag, accuser):
        did = deeds.record(conn, "theft", pid, victim_id="probe_sh_f_victim",
                           county_id=county, minute=1440 * 300 + len(tag),
                           crime_key="theft", deed_id=f"deed_sh_f_{tag}",
                           witnesses=[accuser])
        return did

    d1 = mint("a", "probe_sh_f_stranger")
    cid1 = deeds.press(conn, "probe_sh_f_stranger", d1)
    k1 = je.case_of(conn, cid1)
    check("pressing a deed of the lord's binds it over to the SHIRE",
          k1 and k1["court"] == "shire" and k1["state"] == "bound_over"
          and k1["accused_id"] == pid, str(k1)[:200])
    letters = _rows(conn, "MATCH (i:ItemNode) WHERE i.blob CONTAINS $k "
                          "RETURN i.id, i.blob ORDER BY i.id", {"k": cid1})
    blobs = [json.loads(b) for _i, b in letters]
    check("...and a sealed SUMMONS is sent him (an instrument, to him, "
          "naming the matter and the town)",
          len(blobs) == 1 and blobs[0]["intent"] == "court_summons"
          and blobs[0]["recipient_cid"] == pid
          and blobs[0]["origin"] == "instrument"
          and "the shire" in blobs[0]["body"]
          and hall["town_name"] in blobs[0]["body"]
          and jm.case_word("theft") in blobs[0]["body"], str(blobs)[:300])
    sheriff = ss.sheriff_of(conn, county, create=False)
    check("...written under the sheriff's hand",
          blobs and blobs[0]["sender_cid"] == sheriff, "")
    check("...to the quarter day that will hear it (an open sitting passed over), which the letter names",
          ss.quarter_name(ss.hearing_day(conn,
              ss.de_now(conn), county)) in blobs[0]["body"])
    check("the case remembers it was sent (idempotent)",
          k1["detail_obj"].get("summons_sent")
          and ss.on_pressed(conn, cid1, "probe_sh_f_stranger") is None
          and len(_rows(conn, "MATCH (i:ItemNode) WHERE i.blob CONTAINS $k "
                              "RETURN i.id", {"k": cid1})) == 1)
    n_word = _one(conn, "MATCH (e:EventNode) WHERE e.template_key = "
                        "'word_accusation' RETURN count(e)")[0]
    check("a STRANGER's accusation sends no word by mouth", int(n_word) == 0,
          str(n_word))
    d2 = mint("b", "probe_sh_f_kin")
    # CASES C1 (4f.2): a doer already standing charged with this crime is not charged twice (a
    # second press folds into that case, which told the lord already) - close the stranger's.
    je._set_case(conn, cid1, state="settled")
    cid2 = deeds.press(conn, "probe_sh_f_kin", d2)
    ev = _rows(conn, "MATCH (e:EventNode) WHERE e.template_key = "
                     "'word_accusation' RETURN e.id, e.detail")
    facts = (json.loads(ev[0][1]).get("word") or {}).get("facts") if ev else []
    check("a HOUSEHOLD accuser's act is carried to him by mouth: 'X has gone "
          "to the liege's court against you'",
          len(ev) == 1 and facts and "liege's court" in facts[0]
          and "probe_sh_f_kin" in facts[0], str(ev)[:300])
    check("...and he is summoned too",
          len(_rows(conn, "MATCH (i:ItemNode) WHERE i.blob CONTAINS $k "
                          "RETURN i.id", {"k": cid2})) == 1)
    # a deed of anyone else's sends the lord nothing
    _soul(conn, "probe_sh_f_other", noble=True)
    d3 = deeds.record(conn, "theft", "probe_sh_f_other",
                      victim_id="probe_sh_f_victim", county_id=county,
                      minute=1440 * 300 + 9, crime_key="theft",
                      deed_id="deed_sh_f_c", witnesses=["probe_sh_f_stranger"])
    cid3 = deeds.press(conn, "probe_sh_f_stranger", d3)
    check("a deed of ANOTHER noble sends the lord no summons",
          cid3 and not _rows(conn, "MATCH (i:ItemNode) WHERE i.blob CONTAINS "
                                   "$k RETURN i.id", {"k": cid3}))
    _clear_shire(conn, county)


# ---------------------------------------------------------------------------
# G. kin summoned
# ---------------------------------------------------------------------------

def section_g(conn, pid, county, hall, room):
    print("\nG. kin summoned - away from dawn to dusk")
    from db import word
    from db import idle_engine as ie
    seat = word.seat_of(conn, pid)
    ploc = _loc(conn, pid)
    castle_room = _one(conn, "MATCH (r:LocationNode) WHERE r.type = 'Room' "
                             "AND NOT r.id STARTS WITH 'aaa_probe' "
                             "RETURN r.id ORDER BY r.id")[0]
    _soul(conn, "probe_sh_g_kin", noble=False)
    _soul(conn, "probe_sh_g_acc", noble=True)
    _soul(conn, "probe_sh_g_stranger", noble=False)
    _put(conn, "probe_sh_g_kin", ploc)
    today = _today_ord(conn)
    q_day = next(d for d in range(today + 2, today + 500)
                 if jm.is_shire_day(d))
    sunday = next(d for d in range(today + 2, today + 30)
                  if datetime.date.fromordinal(d).weekday() == 6
                  and not jm.is_shire_day(d))
    plain = next(d for d in range(today + 2, today + 30)
                 if not jm.is_shire_day(d)
                 and datetime.date.fromordinal(d).weekday() != 6)
    _clear_shire(conn, county)
    c1 = _shire_case(conn, "sh_g1", "theft", "probe_sh_g_acc", county,
                     accuser="probe_sh_g_kin", minted=(q_day - 3) * 1440)
    kin = ss.kin_summoned(conn, q_day)
    check("on the sitting day the household accuser is summoned",
          set(kin) == {"probe_sh_g_kin"}
          and kin["probe_sh_g_kin"]["court"] == "shire", str(kin))
    check("on an ordinary day nobody is", ss.kin_summoned(conn, plain) == {})
    # (a) the lord is elsewhere: away at once at dawn, home at dusk
    locations = {pid: room, "probe_sh_g_kin": castle_room}
    out0 = ss.kin_tick(conn, seat, q_day * 1440 + 4 * 60, locations,
                       force=True)
    check("before dawn nobody goes", not out0["out"]
          and "probe_sh_g_kin" in locations)
    out = ss.kin_tick(conn, seat, q_day * 1440 + 7 * 60, locations,
                      force=True)
    check("at dawn the summoned soul is OUT of the castle for the day",
          out["out"] == ["probe_sh_g_kin"]
          and "probe_sh_g_kin" not in locations, str(out))
    check("...the castle tick treats him as away (not stood at a post), and "
          "nobody hunts him", "probe_sh_g_kin" in ss.away_cids(conn)
          and "probe_sh_g_kin" in ie._away_cids(conn, seat))
    out = ss.kin_tick(conn, seat, q_day * 1440 + 12 * 60, locations,
                      force=True)
    check("at noon he is still away - and not sent twice",
          not out["out"] and not out["home"]
          and "probe_sh_g_kin" not in locations)
    out = ss.kin_tick(conn, seat, q_day * 1440 + 18 * 60 + 5, locations,
                      force=True)
    check("at dusk he is brought home to the room he left",
          out["home"] == ["probe_sh_g_kin"]
          and locations.get("probe_sh_g_kin") == castle_room, str(out))
    check("...and is no longer away", "probe_sh_g_kin" not in
          ss.away_cids(conn))
    # (b) the lord is IN the building: he is walked out, never blinked out
    ie._notes.pop("probe_sh_g_kin", None)
    locations = {pid: castle_room, "probe_sh_g_kin": castle_room}
    st = ie.stage_structure(conn, locations)
    out = ss.kin_tick(conn, seat, q_day * 1440 + 8 * 60, locations,
                      force=True)
    walk = (ie._notes.get("probe_sh_g_kin") or {}).get("goto") or {}
    in_view = bool(st) and ie._room_struct(conn, castle_room) == st
    check("in the lord's own building the summoned soul WALKS to the door - "
          "not teleported (walk-only law)",
          not in_view or ("probe_sh_g_kin" in locations
                          and walk.get("purpose") == "leave_building"),
          f"in_view={in_view} loc={locations.get('probe_sh_g_kin')} "
          f"walk={walk}")
    ie._notes.pop("probe_sh_g_kin", None)
    # a long jump: the record is struck by the daily pass
    state = je._load_state(conn)
    state[ss.KIN_AWAY_KEY] = {"probe_sh_g_kin": {"day": q_day, "home": "x"}}
    check("a long jump leaves nobody away for ever (the daily pass strikes "
          "the record)", ss.day_pass(state, q_day + 1) == 1
          and not state[ss.KIN_AWAY_KEY])
    je._save_state(conn, {k: v for k, v in state.items()
                          if k != ss.KIN_AWAY_KEY})
    # (c) the church court's day: Sunday
    conn.execute("MATCH (k:CaseNode) WHERE k.id STARTS WITH 'case_sh_g' "
                 "DELETE k")
    conn.execute("MATCH (k:CaseNode {id: 'case_sh_g1'}) DELETE k")
    je.mint_case(conn, "sh_g_church", "fornication",
                 accused_id="probe_sh_g_stranger",
                 accuser_id="probe_sh_g_kin", county_id=county,
                 minted_minute=(sunday - 2) * 1440, court="church",
                 state="accused")
    kin_c = ss.kin_summoned(conn, sunday)
    check("a case before the CHURCH court summons the household too, on its "
          "Sunday", set(kin_c) == {"probe_sh_g_kin"}
          and kin_c["probe_sh_g_kin"]["court"] == "church", str(kin_c))
    locations = {pid: room, "probe_sh_g_kin": castle_room}
    ss.kin_tick(conn, seat, sunday * 1440 + 9 * 60, locations, force=True)
    gone = "probe_sh_g_kin" not in locations
    ss.kin_tick(conn, seat, sunday * 1440 + 19 * 60, locations, force=True)
    check("...he is away that Sunday and home after",
          gone and locations.get("probe_sh_g_kin") == castle_room)
    # (d) a stranger to the house is never summoned away
    conn.execute("MATCH (k:CaseNode) WHERE k.court = 'church' "
                 "AND k.county_id = $c DELETE k", {"c": county})
    je.mint_case(conn, "sh_g_church2", "fornication",
                 accused_id="probe_sh_g_stranger", accuser_id="",
                 county_id=county, minted_minute=(sunday - 2) * 1440,
                 court="church", state="accused")
    check("a matter touching nobody of the household takes nobody away",
          ss.kin_summoned(conn, sunday) == {})
    conn.execute("MATCH (k:CaseNode) WHERE k.court = 'church' "
                 "AND k.county_id = $c DELETE k", {"c": county})


# ---------------------------------------------------------------------------
# H. the arithmetic shire
# ---------------------------------------------------------------------------

def _stage_blood(conn, county, accused, key, shire_day):
    """A red-hand slaying whose iron betrays, bound over to the shire, and the
    daily-pass cursor on the eve of the quarter day."""
    conn.execute("MATCH (k:CaseNode {id: $id}) DELETE k",
                 {"id": f"case_{key}"})
    conn.execute("MATCH (c:Character {id: $a}) SET c.gold = 500, "
                 "c.oft_guilty = 0, c.gaoled_until_day = 0", {"a": accused})
    conn.execute("MATCH (c:Character {id: 'probe_sh_h_sister'}) "
                 "SET c.gold = 0")
    conn.execute("MATCH (:Character {id: $a})-[r:OWES_DEBT]->() DELETE r",
                 {"a": accused})
    cid = je.mint_murder_case(conn, key, accused, "probe_sh_h_dead", "",
                              (shire_day - 10) * 1440)
    kase = je.case_of(conn, cid)
    det = kase["detail_obj"]
    det["identified"] = True                  # red hand: oath-barred
    kase["detail_obj"] = det
    je._save_case_detail(conn, kase)
    st = je._load_state(conn)
    st["day"] = shire_day - 4
    st.pop(je.SHIRE_HELD_KEY, None)
    je._save_state(conn, st)
    return cid


def section_h(conn, pid, county):
    print("\nH. the arithmetic shire - held for the lord, equivalent to a jump")
    shire_day = next(d for d in range(_today_ord(conn) + 3,
                                      _today_ord(conn) + 700)
                     if jm.is_shire_day(d))
    _clear_shire(conn, county)
    for cid in ("probe_sh_h_npc", "probe_sh_h_dead", "probe_sh_h_sister"):
        _soul(conn, cid, gold=500, noble=cid == "probe_sh_h_npc")
    _edge(conn, "MARRIED_TO", "probe_sh_h_sister", "probe_sh_h_dead")
    # a murder by a foul-iron key, so the shire's iron betrays
    key = _foul_key("ev_sh_h")
    # (1) NPC vs NPC: doomed on the quarter day, as ever - nothing held
    cid = _stage_blood(conn, county, "probe_sh_h_npc", key, shire_day)
    for d in range(shire_day - 3, shire_day + 1):
        je.daily_pass(conn, d, [])
    walked = je.case_of(conn, cid)
    wdoom = dict(walked["detail_obj"].get("doom") or {})
    check("a matter the lord has no stake in is doomed ON the quarter day "
          "(nothing is held)", walked["state"] == "settled"
          and wdoom.get("kind") == "guilty_wergild"
          and not je._load_state(conn).get(je.SHIRE_HELD_KEY),
          f"{walked['state']} {wdoom}")
    cid = _stage_blood(conn, county, "probe_sh_h_npc", key, shire_day)
    je.daily_pass(conn, shire_day + 1, [])           # one 5-day jump
    jumped = je.case_of(conn, cid)["detail_obj"].get("doom") or {}
    check("N daily passes == one N-day jump (the shire agrees)",
          jumped.get("kind") == wdoom.get("kind")
          and jumped.get("paid") == wdoom.get("paid")
          and jumped.get("owed") == wdoom.get("owed"),
          f"walked={wdoom} jumped={jumped}")
    # (2) the lord has a stake: HELD for the sitting
    cid = _stage_blood(conn, county, "probe_sh_h_npc", key, shire_day)
    conn.execute("MATCH (k:CaseNode {id: $id}) SET k.accuser_id = $p",
                 {"id": cid, "p": pid})
    check("the lord is the ACCUSER: a stake",
          ss.player_stake(conn, je.case_of(conn, cid)))
    check("an unrelated matter is no stake",
          not ss.player_stake(conn, {"accused_id": "probe_sh_h_npc",
                                     "accuser_id": "probe_sh_h_sister"}))
    for d in range(shire_day - 3, shire_day + 1):
        je.daily_pass(conn, d, [])
    held = je.case_of(conn, cid)
    st = je._load_state(conn)
    check("on the quarter day the lord's own matter is HELD for the sitting "
          "he may attend (still bound over, recorded)",
          held["state"] == "bound_over"
          and cid in (st.get(je.SHIRE_HELD_KEY) or {}).get(str(shire_day), []),
          f"{held['state']} {st.get(je.SHIRE_HELD_KEY)}")
    je.daily_pass(conn, shire_day + 1, [])
    after = je.case_of(conn, cid)
    adoom = after["detail_obj"].get("doom") or {}
    check("...and if he never comes, doomed by the same iron on the first "
          "pass after its day, as of ITS day",
          after["state"] == "settled"
          and adoom.get("kind") == wdoom.get("kind")
          and adoom.get("day") == shire_day
          and not (je._load_state(conn).get(je.SHIRE_HELD_KEY) or {}),
          f"{after['state']} {adoom}")
    # (3) the same matter, a jump over the quarter day: the same doom
    cid = _stage_blood(conn, county, "probe_sh_h_npc", key, shire_day)
    conn.execute("MATCH (k:CaseNode {id: $id}) SET k.accuser_id = $p",
                 {"id": cid, "p": pid})
    je.daily_pass(conn, shire_day + 1, [])
    j2 = je.case_of(conn, cid)["detail_obj"].get("doom") or {}
    check("a held matter: N daily passes == one jump over its day",
          j2.get("kind") == adoom.get("kind")
          and j2.get("paid") == adoom.get("paid")
          and j2.get("day") == adoom.get("day"), f"walked={adoom} jumped={j2}")
    # (4) the lord's own matter: held, then capped at outlawry
    kcase = _shire_case(conn, _foul_key("sh_h_pl"), "murder", pid, county,
                        accuser="probe_sh_h_sister", victim="probe_sh_h_dead",
                        minted=(shire_day - 10) * 1440,
                        detail={"identified": True, "wergild_denied": True})
    st = je._load_state(conn)
    st["day"] = shire_day - 1
    st.pop(je.SHIRE_HELD_KEY, None)
    je._save_state(conn, st)
    with KillLog() as kl:
        je.daily_pass(conn, shire_day, [])
        mid = je.case_of(conn, kcase["id"])
        je.daily_pass(conn, shire_day + 1, [])
    end = je.case_of(conn, kcase["id"])
    check("the lord's own murder case: held on the day, hanged after by the "
          "court he did not attend (Epic A: play passes to his heir)",
          mid["state"] == "bound_over" and kl.calls == [(pid, "execution")]
          and end["detail_obj"]["doom"]["kind"] == "executed",
          f"{mid['state']} {kl.calls} {end['detail_obj'].get('doom')}")
    conn.execute("MATCH (c:Character {id: $id}) SET c.outlawed = false, "
                 "c.outlawed_day = 0", {"id": pid})
    _clear_shire(conn, county)


# ---------------------------------------------------------------------------

def main():
    print("=== shire probe (Crimes & Punishment C7) ===")
    db_dir = world_paths.db_file()
    print(f"world: {db_dir}")
    db = kuzu.Database(db_dir)
    conn = kuzu.Connection(db)
    try:
        je.configure(conn)
        try:
            deeds.configure(conn)
        except Exception as exc:
            print(f"  [setup] deeds schema: {exc}")
        ms.ensure_schema(conn)
        try:
            from db import death_engine
            death_engine.ensure_schema(conn)
        except Exception as exc:
            print(f"  [setup] death schema: {exc}")
        pid, county, hall, gate, room = _fixture(conn)
        check("the world has a player and a county with a town",
              bool(pid and county and hall), f"{pid} {county}")
        if not (pid and county and hall):
            return
        section_a(conn, county, hall)
        q_day = section_b(conn, pid, county, hall, gate, room)
        section_c(conn, pid, county, hall, gate, room, q_day)
        section_d(conn, pid, county)
        section_e(conn, pid, county)
        section_f(conn, pid, county, hall)
        section_g(conn, pid, county, hall, room)
        section_h(conn, pid, county)
    finally:
        del conn
        db.close()
    print(f"\n=== {PASS} passed, {FAIL} failed ===")
    sys.exit(0 if FAIL == 0 else 1)


if __name__ == "__main__":
    main()
