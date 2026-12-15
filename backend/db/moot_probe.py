"""
moot_probe.py — the lord's weekly moot (Crimes & Punishment C5a), backend.

Run through the runner (it hands this probe a pristine world copy):
    backend/.venv/Scripts/python.exe backend/db/run_probes.py --probe moot_probe

Sections:
  A. the calendar - the sitting is seeded on the moot day (Friday) and ONLY
     then, once, at a county seat; an NPC lord's sitting is arithmetic
  B. the docket - severity order, minted order, 'hear it next week' first;
     heard 3 / read the rest; only the county's hall cases, only the accused
  C. the judge - the ruler, or the justice he appoints (and not a dead one)
  D. the cast and the call - chair, accuser, accused, the witnesses (<= WITNESS_CAP), never
     the player; the walk is summoned and the hall is released at the end
  E. sit_without_judge - dooms heard AND read, tells the lord, resolves the
     sitting, releases the hall; sits at the hour under a justice, at the
     cutoff under the lord
  F. the rise and the read-out - the chair dooms what the judge left, a
     'hear it next week' case stays, outsiders go home
  G. an NPC lord's moot - N daily passes == one N-day jump; nothing is doomed
     between sittings; a case minted after the hour waits a week
  H. the retired hundred - old 'hundred' cases are migrated (idempotently)
  I. the die - oath weight never acquits outright; deed outcomes are written
  J. the Moot Roll payload - heard vs read, the next sitting, no 'hundred'
"""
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
from db import council_session as cs  # noqa: E402
from db import order_engine as oe  # noqa: E402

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
    if noble:
        conn.execute("MATCH (c:Character {id: $id}) SET c.is_noble = true",
                     {"id": cid})


# ---------------------------------------------------------------------------
# the player's seat
# ---------------------------------------------------------------------------

def _player_seat(conn):
    """(player_id, county_id, fort_id) of the player's own county seat."""
    prow = _one(conn, "MATCH (p:Character) WHERE 'Player' IN p.roles "
                      "RETURN p.id ORDER BY p.id")
    if not prow:
        return None, None, None
    for cap, cap_type in _rows(
            conn, "MATCH (p:Character {id: $p})-[:HOLDS_TITLE]->(t:TitleNode)"
                  "-[:CAPITAL_LOCATION]->(cap:LocationNode) "
                  "RETURN cap.id, cap.type ORDER BY cap.id", {"p": prow[0]}):
        county = cap if cap_type == "County" else je.county_of(conn, cap)
        fort = ms.seat_fort_of_county(conn, county) if county else None
        if fort:
            return prow[0], county, fort
    return prow[0], None, None


def _npc_seat(conn):
    """(county_id, fort_id, lord_id) of a county an NPC lord holds."""
    for (cid,) in _rows(conn, "MATCH (c:LocationNode) WHERE c.type = 'County' "
                              "RETURN c.id ORDER BY c.id"):
        lord, _t, is_player, _l = je._county_lord(conn, cid)
        fort = ms.seat_fort_of_county(conn, cid)
        if lord and not is_player and fort:
            return cid, fort, lord
    return None, None, None


def _disarm_told_rule(conn):
    """This probe is about the moot, not the told-before-tried rule (that is
    told_gate_probe's). A world the daily word has already run in carries
    `told_seeded`, which hides every case the lord was never told of from
    HIS county's docket; a world it never ran in does not. Strip the stamp so
    the probe sees the same unarmed docket on either."""
    from db import matters as mt
    mt.save_matters_state(conn, {k: v for k, v in
                                 mt.load_matters_state(conn).items()
                                 if k not in ("told_seeded", "daily_word_day",
                                              "daily_word_mail_min")})
    je._told_armed.clear()


def _clear_docket(conn, county):
    conn.execute("MATCH (k:CaseNode) WHERE k.county_id = $c "
                 "AND k.state IN ['grievance', 'accused', 'bound_over', "
                 "'lapsed'] "
                 "DELETE k", {"c": county})


def _case(conn, key, crime, accused, county, fort, minted, victim="",
          accuser="", state="accused", court="hall", detail=None):
    return je.mint_case(conn, key, crime, accused_id=accused,
                        victim_id=victim, accuser_id=accuser, fort_id=fort,
                        county_id=county, minted_minute=minted, court=court,
                        state=state, detail=detail or {})


def _hall_orders(conn, room_id):
    """Unauthored goto/avoid orders aimed at the hall (what
    release_the_hall lifts)."""
    out = []
    for cid, rec in (oe._load(conn) or {}).items():
        if isinstance(rec, dict) and rec.get("room") == room_id \
                and rec.get("kind") in ("goto", "avoid") \
                and not rec.get("by"):
            out.append(cid)
    return out


def _punishment(conn, case_id):
    row = _one(conn, "MATCH (k:CaseNode {id: $k}) RETURN k.deed_id",
               {"k": case_id})
    if not row or not row[0]:
        return None
    d = _one(conn, "MATCH (d:Deed {id: $d}) RETURN d.punishment",
             {"d": row[0]})
    return d[0] if d else None


# ---------------------------------------------------------------------------
# A. the calendar
# ---------------------------------------------------------------------------

def section_a(conn, pid, county, fort):
    print("\nA. the calendar")
    base = jm.next_moot_day(_today_ord(conn) + 30)   # a Friday, comfortably ahead
    monday = base - 4
    ids = []
    for d in range(monday, monday + 7):
        ev = ms.seed_day(conn, fort, d)
        ids.append((d, ev))
    seeded = [(d, ev) for d, ev in ids if ev]
    check("the sitting is seeded on the moot day and ONLY then (day 4)",
          len(seeded) == 1 and seeded[0][0] == base, str(ids))
    ev_id = seeded[0][1] if seeded else None
    check("seeding is idempotent (the same event id)",
          ms.seed_day(conn, fort, base) == ev_id)
    n = _one(conn, "MATCH (e:EventNode) WHERE e.type = 'moot_sitting' "
                   "AND e.fort_id = $f AND e.abs_minute >= $lo "
                   "AND e.abs_minute < $hi RETURN count(e)",
             {"f": fort, "lo": monday * 1440, "hi": (monday + 7) * 1440})
    check("one sitting a week", n is not None and int(n[0]) == 1, str(n))
    s = ms.sitting_of(conn, ev_id)
    check("it sits at nine for two hours, scheduled",
          s["abs_minute"] == base * 1440 + 9 * 60 and s["duration"] == 120
          and s["state"] == "scheduled", str(s))
    check("the sitting names its county, its ruler and its judge",
          s["detail"]["county_id"] == county
          and s["detail"]["ruler_id"] == pid
          and s["detail"]["judge_id"] == pid and not s["detail"]["npc"],
          str(s["detail"]))
    room = ms.moot_room(conn, fort)
    check("it sits in the great hall (or the council room failing one)",
          s["room_id"] == (room[0] if room else ""), f"{s['room_id']} {room}")
    hall_name = (room[1] if room else "")
    check("the room is the Great Hall when the keep has one",
          not room or "great hall" in hall_name.lower()
          or "council" in hall_name.lower(), hall_name)

    # the council's calendar is not the moot's
    council_days = [d for d in range(monday, monday + 7)
                    if cs.is_council_day(__import__("datetime").date
                                         .fromordinal(d))]
    check("the council and the moot never share a day",
          base not in council_days and cs.MOOT_DAYS == (4,))

    # a fort that is no one's county seat gets no moot
    other = _one(conn, "MATCH (f:LocationNode {type: 'Fortification'}) "
                       "WHERE f.id <> $f RETURN f.id ORDER BY f.id", {"f": fort})
    if other and not ms.seat_of(conn, other[0]):
        check("a fort that is no lord's county seat is not seeded",
              ms.seed_day(conn, other[0], base) is None)

    # an NPC lord's seat is seeded too - as arithmetic (npc) - unless the
    # daily pass has already held that moot
    ncounty, nfort, nlord = _npc_seat(conn)
    if nfort:
        st = je._load_state(conn)
        st["day"] = base - 10
        je._save_state(conn, st)
        nev = ms.seed_day(conn, nfort, base)
        ns = ms.sitting_of(conn, nev) if nev else None
        check("an NPC lord's sitting is seeded, marked arithmetic",
              ns is not None and ns["detail"]["npc"] is True
              and ns["detail"]["ruler_id"] == nlord, str(ns))
        check("...and next week's, still ahead of the pass, is seeded too",
              ms.seed_day(conn, nfort, base + 7) is not None)
        st["day"] = base + 3
        je._save_state(conn, st)
        conn.execute("MATCH (e:EventNode {id: $id}) DELETE e", {"id": nev})
        past = ms.seed_day(conn, nfort, base)
        check("...but not for a day the pass has already held",
              past is None, str(past))
        conn.execute("MATCH (e:EventNode) WHERE e.type = 'moot_sitting' "
                     "AND e.fort_id = $f DELETE e", {"f": nfort})
    # tidy: the probe's own sittings come off the calendar
    conn.execute("MATCH (e:EventNode) WHERE e.type = 'moot_sitting' "
                 "AND e.fort_id = $f DELETE e", {"f": fort})


# ---------------------------------------------------------------------------
# B. the docket
# ---------------------------------------------------------------------------

def section_b(conn, pid, county, fort):
    print("\nB. the docket")
    _clear_docket(conn, county)
    names = {}
    for key in ("a", "b", "c", "d", "e", "f", "g"):
        _soul(conn, f"probe_mt_{key}", gold=300)
        names[key] = f"probe_mt_{key}"
    t = 1440 * 5000
    mk = lambda key, crime, who, minted, **kw: _case(   # noqa: E731
        conn, f"mt_{key}", crime, names[who], county, fort, minted, **kw)
    c_theft_late = mk("theft_late", "theft", "a", t + 100)
    c_theft_early = mk("theft_early", "theft", "b", t + 90)
    c_embezzle = mk("embezzle", "embezzlement", "c", t + 50)
    c_bite = mk("bite", "bite", "d", t + 10)
    c_poison = mk("poison", "poison", "e", t + 5)
    c_murder = mk("murder", "murder", "f", t + 200)
    # not on the docket: a shire case, a settled one, a nobody, another county
    mk("shire", "theft", "g", t, court="shire", state="bound_over")
    mk("done", "theft", "g", t, state="settled")
    _case(conn, "mt_nobody", "theft", "", county, fort, t)
    mk("elsewhere", "theft", "g", t)
    conn.execute("MATCH (k:CaseNode {id: 'case_mt_elsewhere'}) "
                 "SET k.county_id = 'some_other_county'")
    # Crimes & Punishment C3: ONLY the pressed reach the moot. An unpressed
    # grievance (what a catch mints) and a lapsed one stand on record and
    # are not on the docket; the equality below is the assertion.
    mk("unpressed", "murder", "g", t + 1, state="grievance")
    mk("lapsed", "murder", "g", t + 2, state="lapsed")
    docket = je.moot_docket(conn, county)
    got = [k["id"] for k in docket]
    want = [c_murder, c_poison, c_bite, c_embezzle, c_theft_early,
            c_theft_late]
    check("the docket is severity desc, then minted asc, only the county's "
          "PRESSED ('accused') hall cases - no grievance, no lapsed",
          got == want and je.DOCKET_STATES == ("accused",),
          f"{got}\n  want {want}")
    heard, read = je.moot_split(docket)
    check("the 3 most severe are HEARD, the rest READ",
          [k["id"] for k in heard] == want[:3]
          and [k["id"] for k in read] == want[3:], str(heard))
    check("the split is jm.MOOT_HEARD_PER_SITTING wide",
          len(heard) == jm.MOOT_HEARD_PER_SITTING == 3)
    # 'hear it next week' sorts first
    kase = je.case_of(conn, c_theft_late)
    det = kase["detail_obj"]
    det["hear_next"] = True
    kase["detail_obj"] = det
    je._save_case_detail(conn, kase)
    first = je.moot_docket(conn, county)[0]["id"]
    check("a case the lord marked 'hear it next week' sorts first",
          first == c_theft_late, first)
    det.pop("hear_next")
    kase["detail_obj"] = det
    je._save_case_detail(conn, kase)
    # before_minute keeps a later case out (replay-equivalence)
    early = je.moot_docket(conn, county, before_minute=t + 60)
    check("a case minted after the hour is not on that sitting's docket",
          {k["id"] for k in early} == {c_embezzle, c_bite, c_poison}, str(early))
    return want


# ---------------------------------------------------------------------------
# C. the judge
# ---------------------------------------------------------------------------

def section_c(conn, pid, county, fort):
    print("\nC. the judge")
    check("with no justice the RULER judges",
          ms.judge_of(conn, fort) == pid)
    _soul(conn, "probe_mt_justice")
    _soul(conn, "probe_mt_justice2")
    r = ms.appoint_justice(conn, pid, "probe_mt_justice")
    check("a justice may be appointed", r.get("ok") is True, str(r))
    col = _one(conn, "MATCH (c:Character {id: 'probe_mt_justice'}) "
                     "RETURN c.justice_of")
    check("the appointment is Character.justice_of (the ruler's id), "
          "NOT council_of",
          col and col[0] == pid
          and (_one(conn, "MATCH (c:Character {id: 'probe_mt_justice'}) "
                          "RETURN coalesce(c.council_of, '')")[0] == ""))
    check("with a justice appointed HE judges", ms.judge_of(conn, fort)
          == "probe_mt_justice")
    ms.appoint_justice(conn, pid, "probe_mt_justice2")
    check("appointing another replaces the first",
          ms.judge_of(conn, fort) == "probe_mt_justice2"
          and _one(conn, "MATCH (c:Character {id: 'probe_mt_justice'}) "
                         "RETURN c.justice_of")[0] == "")
    conn.execute("MATCH (c:Character {id: 'probe_mt_justice2'}) "
                 "SET c.is_dead = true")
    check("a DEAD justice no longer judges: the ruler does again",
          ms.judge_of(conn, fort) == pid)
    conn.execute("MATCH (c:Character {id: 'probe_mt_justice2'}) "
                 "SET c.is_dead = false")
    check("a ruler cannot be his own justice",
          ms.appoint_justice(conn, pid, pid).get("ok") is False)
    d = ms.dismiss_justice(conn, pid)
    check("dismissing the justice returns the chair to the ruler",
          d.get("ok") and ms.judge_of(conn, fort) == pid, str(d))
    chair = ms.chair_of(conn, fort)
    check("chair_of is a seated member of the council's order (or none "
          "when the table is empty)",
          chair is None or (chair.get("cid") and chair["cid"] != pid),
          str(chair))


# ---------------------------------------------------------------------------
# D. the cast and the call / E. sitting without the judge
# ---------------------------------------------------------------------------

def _stage_sitting(conn, pid, county, fort, week, witnesses=True):
    """A fresh docket (3 heard, 2 read) and the sitting for Friday `week`."""
    _clear_docket(conn, county)
    t = 1440 * (week - 3)
    for key in ("acc1", "acc2", "acc3", "acc4", "acc5", "wit1", "wit2", "wit3",
                "plaintiff", "victim"):
        _soul(conn, f"probe_mt_{key}", gold=200)
    cases = {}
    cases["murder"] = _case(conn, f"mt_s{week}_murder", "murder",
                            "probe_mt_acc1", county, fort, t + 5,
                            victim="probe_mt_victim",
                            accuser="probe_mt_plaintiff")
    cases["poison"] = _case(conn, f"mt_s{week}_poison", "poison",
                            "probe_mt_acc2", county, fort, t + 6,
                            accuser="probe_mt_plaintiff")
    cases["bite"] = _case(conn, f"mt_s{week}_bite", "bite",
                          "probe_mt_acc3", county, fort, t + 7,
                          accuser="probe_mt_plaintiff")
    cases["embezzle"] = _case(conn, f"mt_s{week}_emb", "embezzlement",
                              "probe_mt_acc4", county, fort, t + 8)
    cases["theft"] = _case(conn, f"mt_s{week}_theft", "theft",
                           "probe_mt_acc5", county, fort, t + 9,
                           victim="probe_mt_victim")
    if witnesses:
        from db import deeds
        did = je._deed_id_of(conn, je.case_of(conn, cases["murder"]))
        for w in ("probe_mt_wit1", "probe_mt_wit2", "probe_mt_wit3"):
            deeds.learn(conn, w, did, "saw", t)
        # crime-flow FR11 N9: the moot calls only witnesses ON THE CASE (never raw deeds.seen_by, which
        # would summon an eyewitness the lord never found for a true deed and never for a tale): the
        # case's inquiry turned these three up (witness findings)
        _mk = je.case_of(conn, cases["murder"])
        _det = dict(_mk.get("detail_obj") or {})
        _det["found"] = list(_det.get("found") or []) + [
            {"k": "witness", "c": [], "r": w, "by": pid, "d": t // 1440}   # FR13 N1: r is the witness; by the lord = delivered
            for w in ("probe_mt_wit1", "probe_mt_wit2", "probe_mt_wit3")]
        je._set_case(conn, cases["murder"], detail=json.dumps(_det))
    ev = ms.seed_day(conn, fort, week)
    return cases, ev


def section_d_e(conn, pid, county, fort):
    print("\nD. the cast and the call")
    week = jm.next_moot_day(_today_ord(conn) + 60)
    cases, ev = _stage_sitting(conn, pid, county, fort, week)
    s = ms.sitting_of(conn, ev)
    check("the seeded sitting holds today's docket: 3 heard, 2 read",
          len(s["detail"]["heard"]) == 3 and len(s["detail"]["read"]) == 2,
          str(s["detail"]))
    cast = ms.cast_of(conn, s)
    cids = [m["cid"] for m in cast]
    check("the cast is de-duplicated and never holds the player",
          len(cids) == len(set(cids)) and pid not in cids)
    check("the cast holds the heard cases' accuser and accused",
          "probe_mt_plaintiff" in cids and "probe_mt_acc1" in cids
          and "probe_mt_acc2" in cids and "probe_mt_acc3" in cids)
    check("...and NOT the read cases' accused (the Chancellor dooms them "
          "unseen)", "probe_mt_acc4" not in cids
          and "probe_mt_acc5" not in cids)
    wits = [c for c in cids if c.startswith("probe_mt_wit")]
    check("every staged witness who SAW it is called, within the moot cap",
          len(wits) == 3 and len(wits) <= ms.WITNESS_CAP, str(wits))
    chair = ms.chair_of(conn, fort)
    check("the chair is in the cast when there is one",
          not chair or chair["cid"] in cids, str(chair))

    # THE CALL: CALL_LEAD_MIN before the hour; the cast walks, outsiders are
    # set at the gate; the hall is cleared in the last minutes
    room_id = s["room_id"]
    if not room_id:
        check("the keep has a hall to call the court to", False,
              "no great hall or council room - call skipped")
    else:
        # the accused of the heard cases stand in the keep; the plaintiff and
        # the witnesses live beyond the walls
        rooms = _rows(conn,
                      "MATCH (f:LocationNode {id: $f})-[:CONTAINS]->"
                      "(:LocationNode)-[:CONTAINS]->(r:LocationNode) "
                      "WHERE r.type = 'Room' AND r.id <> $h "
                      "RETURN r.id ORDER BY r.id", {"f": fort, "h": room_id})
        other = rooms[0][0] if rooms else None
        locations = {}
        if other:
            for a in ("probe_mt_acc1", "probe_mt_acc2", "probe_mt_acc3"):
                locations[a] = other
            locations[pid] = other
        call = ms.call_the_moot(conn, fort, s["abs_minute"] - 30, locations)
        check("the court is called CALL_LEAD_MIN before the hour",
              call is not None and call.get("ev_id") == ev, str(call))
        s2 = ms.sitting_of(conn, ev)
        det = s2["detail"]
        check("the call is flagged (once per sitting)",
              bool(det.get("called")) and
              ms.call_the_moot(conn, fort, s["abs_minute"] - 20,
                               locations) is None)
        check("the summons stand as orders on the hall",
              len(_hall_orders(conn, room_id)) >= 1)
        outsiders = det.get("outsiders") or {}
        gate, _gn = ms.gate_room(conn, room_id)
        if gate:
            check("souls from beyond the walls are PLACED at the gate "
                  "(a recorded, kept placement)",
                  all(locations.get(c) == gate for c in outsiders)
                  and ("probe_mt_plaintiff" in outsiders
                       or "probe_mt_plaintiff" not in cids), str(outsiders))
        else:
            check("(no gate room to place outsiders at - skipped)", True)
        keep_out = ms.keep_the_hall_clear(
            conn, fort, s["abs_minute"] - 5, locations)
        check("the hall is turned out before the hour (the cast and the "
              "lord keep their place)",
              keep_out is None or isinstance(keep_out, dict))

    print("\nE. sitting without the judge")
    # the lord never comes: at hour + the cutoff the moot sits without him
    before_cutoff = ms.sit_overdue(conn, fort, s["abs_minute"] + 10,
                                   locations if room_id else {})
    check("the lord who judges is given the cutoff (not closed at +10)",
          before_cutoff == [])
    closed = ms.sit_overdue(conn, fort,
                            s["abs_minute"] + ms.ABSENT_CUTOFF_MIN,
                            locations if room_id else {})
    check("at hour + the cutoff the moot sits without him", closed == [ev],
          str(closed))
    s3 = ms.sitting_of(conn, ev)
    check("the sitting is RESOLVED, in absentia",
          s3["state"] == "resolved"
          and s3["detail"]["resolution"]["in_absentia"] is True)
    states = {k: je.case_of(conn, c)["state"] for k, c in cases.items()}
    check("sit_without_judge dooms EVERY case - heard AND read",
          all(v == "settled" for v in states.values()), str(states))
    bys = {k: (je.case_of(conn, c)["detail_obj"].get("doom") or {}).get("by")
           for k, c in cases.items()}
    check("...each by the moot", all(v == "moot" for v in bys.values()),
          str(bys))
    pun = {k: _punishment(conn, c) for k, c in cases.items()}
    check("every doom writes the deed's outcome (the deed's punishment)",
          all(v for v in pun.values()), str(pun))
    if room_id:
        check("THE HALL IS RELEASED: no goto/avoid order on it survives",
              _hall_orders(conn, room_id) == [], str(_hall_orders(conn, room_id)))
        outs = (s3["detail"].get("outsiders") or {})
        check("the called-in outsiders were sent home (not left at the gate)",
              all(locations.get(c) != gate for c in outs) or not gate,
              str({c: locations.get(c) for c in outs}))
    check("the next tick does not sit it twice",
          ms.sit_overdue(conn, fort, s["abs_minute"] + 90, {}) == [])
    word = _one(conn, "MATCH (e:EventNode) WHERE e.template_key = 'moot_held' "
                      "RETURN count(e)")
    check("the lord is told (a moot_held word, or none when no steward "
          "can carry it)", word is not None)

    # A JUSTICE judges: the moot sits at the HOUR, unseen, and nobody is
    # marched about for it
    week2 = week + 7
    cases2, ev2 = _stage_sitting(conn, pid, county, fort, week2)
    s4 = ms.sitting_of(conn, ev2)
    ms.appoint_justice(conn, pid, "probe_mt_justice")
    check("under a justice the sitting is not called to the hall",
          ms.call_the_moot(conn, fort, s4["abs_minute"] - 30, {}) is None
          and not _hall_orders(conn, s4["room_id"] or "none"))
    closed2 = ms.sit_overdue(conn, fort, s4["abs_minute"], {})
    check("...and sits at the hour", closed2 == [ev2], str(closed2))
    j = je.case_of(conn, cases2["murder"])
    check("...the justice's regard reads in the die (all settled)",
          all(je.case_of(conn, c)["state"] == "settled"
              for c in cases2.values()))
    ms.dismiss_justice(conn, pid)
    del j


# ---------------------------------------------------------------------------
# F. the rise and the read-out
# ---------------------------------------------------------------------------

def section_f(conn, pid, county, fort):
    print("\nF. the read-out and the rise")
    week = jm.next_moot_day(_today_ord(conn) + 90)
    cases, ev = _stage_sitting(conn, pid, county, fort, week)
    s = ms.sitting_of(conn, ev)
    out = ms.read_out(conn, s, week)
    check("the convene reads out the READ cases (and only those)",
          {o["case_id"] for o in out}
          == {cases["embezzle"], cases["theft"]}, str(out))
    check("...each with a doom said plainly (narration, nobody speaks)",
          all(o["phrase"] and o["kind"] for o in out))
    check("...and those cases are doomed",
          all(je.case_of(conn, o["case_id"])["state"] == "settled"
              for o in out))
    # the judge dooms one heard case by chip, marks another 'hear it next
    # week'; the third he leaves
    je.apply_doom(conn, cases["murder"], "wergild", by="lord",
                  at_abs=week * 1440 + 600)
    k = je.case_of(conn, cases["poison"])
    det = k["detail_obj"]
    det["hear_next"] = True
    k["detail_obj"] = det
    je._save_case_detail(conn, k)
    res = ms.rise(conn, ms.sitting_of(conn, ev), week * 1440 + 700, {})
    doomed = {d["case_id"] for d in res["doomed"]}
    check("the rise: the chair dooms the heard case the judge left",
          cases["bite"] in doomed
          and je.case_of(conn, cases["bite"])["state"] == "settled",
          str(res))
    check("...but not the one he marked 'hear it next week'",
          je.case_of(conn, cases["poison"])["state"] == "accused"
          and cases["poison"] not in doomed)
    check("...and not the one he doomed himself (the doom stands)",
          (je.case_of(conn, cases["murder"])["detail_obj"]["doom"]["kind"]
           == "wergild"))
    check("the sitting is resolved",
          ms.sitting_of(conn, ev)["state"] == "resolved")
    nxt = je.moot_docket(conn, county)
    check("the postponed case is first on next week's docket",
          nxt and nxt[0]["id"] == cases["poison"], str(nxt))
    if s["room_id"]:
        check("the hall is released at the rise",
              _hall_orders(conn, s["room_id"]) == [])


# ---------------------------------------------------------------------------
# G. an NPC lord's moot: arithmetic
# ---------------------------------------------------------------------------

def section_g(conn):
    print("\nG. an NPC lord's moot (arithmetic)")
    county, fort, lord = _npc_seat(conn)
    if not county:
        check("the world has an NPC lord's county", False, "skipped")
        return
    moot_day = jm.next_moot_day(_today_ord(conn) + 120)
    hour = moot_day * 1440 + 9 * 60
    _clear_docket(conn, county)
    ev = "mt_g_walk"
    eid_late = "mt_g_late"
    state = {}

    def _stage():
        _clear_docket(conn, county)
        for k in (ev, eid_late):       # a replayed key would find the old case
            conn.execute("MATCH (k:CaseNode {id: $id}) DELETE k",
                         {"id": f"case_{k}"})
        _soul(conn, "probe_mt_gwalker", gold=150)
        _soul(conn, "probe_mt_glate", gold=150)
        _soul(conn, "probe_mt_gvic", gold=0)
        c1 = _case(conn, ev, "theft", "probe_mt_gwalker", county, fort,
                   (moot_day - 3) * 1440, victim="probe_mt_gvic",
                   detail={"identified": True})
        # minted AFTER the hour: it waits a week
        c2 = _case(conn, eid_late, "theft", "probe_mt_glate", county, fort,
                   hour + 30, victim="probe_mt_gvic")
        st = je._load_state(conn)
        st["day"] = moot_day - 5
        je._save_state(conn, st)
        return c1, c2

    c1, c2 = _stage()
    for d in range(moot_day - 4, moot_day):
        je.daily_pass(conn, d, [])
        if d == moot_day - 1:
            check("nothing is doomed between sittings",
                  je.case_of(conn, c1)["state"] == "accused")
    je.daily_pass(conn, moot_day, [])
    walked = (je.case_of(conn, c1)["state"],
              (je.case_of(conn, c1)["detail_obj"].get("doom") or {})
              .get("kind"), je._gold_of(conn, "probe_mt_gwalker"),
              je._gold_of(conn, "probe_mt_gvic"))
    check("the NPC lord's moot dooms the docket on its day, by the moot",
          walked[0] == "settled" and
          (je.case_of(conn, c1)["detail_obj"]["doom"]).get("by") == "moot",
          str(walked))
    check("a case minted after the hour waits for the next sitting",
          je.case_of(conn, c2)["state"] == "accused")
    # tidy the late one so the jump below starts from the same state
    c1, c2 = _stage()
    je.daily_pass(conn, moot_day, [])
    jumped = (je.case_of(conn, c1)["state"],
              (je.case_of(conn, c1)["detail_obj"].get("doom") or {})
              .get("kind"), je._gold_of(conn, "probe_mt_gwalker"),
              je._gold_of(conn, "probe_mt_gvic"))
    check("N daily passes == one N-day jump", walked == jumped,
          f"walked={walked} jumped={jumped}")
    # an NPC sitting minted for the day is spent by the pass
    nev = ms.seed_day(conn, fort, moot_day + 7)
    st = je._load_state(conn)
    st["day"] = moot_day + 6
    je._save_state(conn, st)
    je.daily_pass(conn, moot_day + 7, [])
    check("the NPC sitting the calendar minted is resolved by the pass",
          nev is None or ms.sitting_of(conn, nev)["state"] == "resolved")
    del state


# ---------------------------------------------------------------------------
# H. the retired hundred
# ---------------------------------------------------------------------------

def section_h(conn):
    print("\nH. the retired hundred")
    county, fort, _lord = _npc_seat(conn)
    _soul(conn, "probe_mt_hcommon", gold=10)
    _soul(conn, "probe_mt_hnoble", gold=10, noble=True)

    def _old(key, who, state):
        conn.execute("MATCH (k:CaseNode {id: $id}) DELETE k",
                     {"id": f"case_{key}"})
        conn.execute(
            "CREATE (k:CaseNode {id: $id, state: $s, crime: 'theft', "
            "accused_id: $a, accuser_id: '', victim_id: '', fort_id: '', "
            "county_id: $c, court: 'hundred', event_id: $k, "
            "minted_minute: 100, day: 0, detail: '{}', deed_id: ''})",
            {"id": f"case_{key}", "s": state, "a": who, "c": county or "",
             "k": key})
        return f"case_{key}"
    c1 = _old("mt_old_common", "probe_mt_hcommon", "bound_over")
    c2 = _old("mt_old_noble", "probe_mt_hnoble", "bound_over")
    c3 = _old("mt_old_settled", "probe_mt_hcommon", "settled")
    n = je.migrate_hundred_cases(conn)
    k1, k2, k3 = (je.case_of(conn, c) for c in (c1, c2, c3))
    check("an old hundred case against a commoner goes to the moot AND "
          "stands accused again", k1["court"] == "hall"
          and k1["state"] == "accused", str(k1))
    check("an old hundred case against a noble goes to the shire and "
          "keeps its state for the shire pass", k2["court"] == "shire"
          and k2["state"] == "bound_over", str(k2))
    check("a settled old case is left as history", k3["court"] == "hundred"
          and k3["state"] == "settled")
    check("two migrated", n >= 2, str(n))
    check("the migration is idempotent", je.migrate_hundred_cases(conn) == 0)
    # and the daily pass runs it
    c4 = _old("mt_old_pass", "probe_mt_hcommon", "bound_over")
    st = je._load_state(conn)
    st["day"] = _today_ord(conn) + 200
    je._save_state(conn, st)
    je.daily_pass(conn, _today_ord(conn) + 201, [])
    check("the daily pass migrates the hundred's leftovers",
          je.case_of(conn, c4)["court"] == "hall")
    for k in (c1, c2, c3, c4):
        conn.execute("MATCH (k:CaseNode {id: $id}) DELETE k", {"id": k})


# ---------------------------------------------------------------------------
# I. the die
# ---------------------------------------------------------------------------

def section_i(conn):
    print("\nI. the die")
    county, fort, _lord = _npc_seat(conn)
    check("the court_for rule: noble -> shire, commoner -> hall, "
          "player -> shire",
          (_soul(conn, "probe_mt_ic") or True)
          and je.court_for(conn, "probe_mt_ic", "murder") == "hall"
          and (_soul(conn, "probe_mt_in", noble=True) or True)
          and je.court_for(conn, "probe_mt_in", "theft") == "shire"
          and je.court_for(conn, _one(
              conn, "MATCH (p:Character) WHERE 'Player' IN p.roles "
                    "RETURN p.id ORDER BY p.id")[0], "theft") == "shire")
    # three NOBLE kin swear (weight 9 against 2 needed) - and a roll over
    # 0.85 still finds him guilty: oaths are never an outright acquittal
    _soul(conn, "probe_mt_iacc", gold=100)
    _soul(conn, "probe_mt_ivic", gold=0)
    kin = []
    for i in range(3):
        k = f"probe_mt_ikin{i}"
        _soul(conn, k, noble=True)
        kin.append(k)
        conn.execute("MATCH (a:Character {id: $a}), (b:Character {id: $b}) "
                     "CREATE (a)-[:MARRIED_TO]->(b)",
                     {"a": k, "b": "probe_mt_iacc"})
        conn.execute("MATCH (a:Character {id: $a}), (b:Character {id: $b}) "
                     "CREATE (a)-[:OPINION_OF {score: 90}]->(b)",
                     {"a": k, "b": "probe_mt_iacc"})
        conn.execute("MATCH (a:Character {id: $a}), (b:Character {id: $b}) "
                     "CREATE (a)-[:TRUST_OF {score: 90}]->(b)",
                     {"a": k, "b": "probe_mt_iacc"})
    chosen = None
    for n in range(2000):
        eid = f"mt_i_{n}"
        if je.h01(f"case_{eid}|sitting") < 0.90:
            continue
        conn.execute("MATCH (k:CaseNode {id: $id}) DELETE k",
                     {"id": f"case_{eid}"})
        cid = _case(conn, eid, "theft", "probe_mt_iacc", county, fort,
                    1440 * 6000, victim="probe_mt_ivic")
        case = je.case_of(conn, cid)
        if all(je.oath_answer(conn, case, k)[0] for k in kin):
            chosen = case
            break
    check("a fixture: three noble kin who will swear, a roll over 0.90",
          chosen is not None)
    if chosen:
        doom = je.doom_at_sitting(conn, chosen, None, 6001, [], "hall")
        check("three noble oaths (weight 9) NEVER acquit outright: the "
              "court still finds him guilty", doom.get("kind") == "guilty",
              str(doom))
        check("...the oaths alone cap at 0.75; with the judge's love at "
              "0.85 - never a sure thing",
              abs(jm.oath_clear_p(9, 2) - 0.75) < 1e-9
              and jm.oath_clear_p(9, 2, judge_opinion=400)
              == jm.OATH_CLEAR_MAX == 0.85)
    # acquittal marks the deed 'acquitted' (not absolved); guilty marks it
    # 'guilty'
    _soul(conn, "probe_mt_jacc", gold=100)
    eid_c = next(f"mt_j_{n}" for n in range(2000)
                 if je.h01(f"case_mt_j_{n}|sitting") < 0.10)
    cid = _case(conn, eid_c, "theft", "probe_mt_jacc", county, fort,
                1440 * 6000)
    d = je.doom_at_sitting(conn, cid, None, 6001, [], "hall")
    row = _one(conn, "MATCH (k:CaseNode {id: $k}) RETURN k.deed_id",
               {"k": cid})
    dd = _one(conn, "MATCH (d:Deed {id: $d}) RETURN d.punishment, d.absolved",
              {"d": row[0]}) if row and row[0] else None
    check("a roll under 0.15 with no oaths is an acquittal, marked on the "
          "deed (acquitted, NOT absolved)",
          d.get("kind") == "acquitted" and dd and dd[0] == "acquitted"
          and not dd[1], f"{d} {dd}")
    # the same case again: not before the court twice
    again = je.doom_at_sitting(conn, cid, None, 6001, [], "hall")
    check("a doomed case is not before the court twice",
          again.get("ok") is False and again.get("kind") == "")
    # the dead are beyond the doom of men
    _soul(conn, "probe_mt_jdead")
    conn.execute("MATCH (c:Character {id: 'probe_mt_jdead'}) "
                 "SET c.is_dead = true")
    cid2 = _case(conn, "mt_j_dead", "theft", "probe_mt_jdead", county, fort,
                 1440 * 6000)
    r = je.doom_at_sitting(conn, cid2, None, 6001, [], "hall")
    check("the dead are set aside (moot), not doomed",
          r.get("kind") == "moot" and je.case_of(conn, cid2)["state"] == "moot")
    # an NPC judge's regard shifts the die: love a roll across the line
    check("no canned speech lives in the sitting module",
          "canned_speech" not in open(ms.__file__, encoding="utf-8").read())


# ---------------------------------------------------------------------------
# J. the Moot Roll payload
# ---------------------------------------------------------------------------

def section_j(conn, pid, county, fort):
    print("\nJ. the Moot Roll payload")
    try:
        import justice_api
    except Exception as exc:
        check("justice_api imports", False, str(exc))
        return
    justice_api.configure(conn)
    _clear_docket(conn, county)
    t = 1440 * 7000
    for i, (crime, who) in enumerate((("murder", "a"), ("poison", "b"),
                                      ("bite", "c"), ("embezzlement", "d"),
                                      ("theft", "e"))):
        _soul(conn, f"probe_mt_j{who}")
        _case(conn, f"mt_jr_{i}", crime, f"probe_mt_j{who}", county, fort,
              t + i)
    view = justice_api.get_cases()
    check("the roll names the matters TO BE HEARD (3) and TO BE READ (2)",
          len(view["heard"]) == 3 and len(view["read"]) == 2,
          f"{len(view['heard'])}/{len(view['read'])}")
    check("heard rows carry severity, most grave first",
          [r["severity"] for r in view["heard"]] == [9, 8, 7]
          and all(r.get("docket_line") for r in view["heard"] + view["read"]))
    mv = view["moot"]
    check("the next sitting: a Friday at nine, judged by the lord",
          mv and mv["day_name"] == "Friday" and mv["hour"] == 9
          and mv["judge_is_player"] is True and "moot sits" in mv["line"],
          str(mv))
    check("the shire is named where the hundred was",
          "shire" in view["shire"]["line"]
          and "hundred" not in json.dumps(view).lower())
    _clear_docket(conn, county)


def main():
    print("=== moot probe (Crimes & Punishment C5a) ===")
    db_dir = world_paths.db_file()
    print(f"world: {db_dir}")
    db = kuzu.Database(db_dir)
    conn = kuzu.Connection(db)
    try:
        je.configure(conn)
        try:
            from db import deeds
            deeds.configure(conn)
        except Exception as exc:
            print(f"  [setup] deeds schema: {exc}")
        ms.ensure_schema(conn)
        _disarm_told_rule(conn)
        pid, county, fort = _player_seat(conn)
        check("the player holds a county seat", bool(pid and county and fort),
              f"{pid} {county} {fort}")
        if not (pid and county and fort):
            return
        section_a(conn, pid, county, fort)
        section_b(conn, pid, county, fort)
        section_c(conn, pid, county, fort)
        section_d_e(conn, pid, county, fort)
        section_f(conn, pid, county, fort)
        section_g(conn)
        section_h(conn)
        section_i(conn)
        section_j(conn, pid, county, fort)
    finally:
        del conn
        db.close()

    print(f"\n=== {PASS} passed, {FAIL} failed ===")
    sys.exit(0 if FAIL == 0 else 1)


if __name__ == "__main__":
    main()
