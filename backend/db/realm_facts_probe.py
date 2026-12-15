"""
realm_facts_probe.py - headless probe for macro economy M7: what a soul knows of
the state of its realm (db/realm_facts.py), the FACTS lines the dialogue prompt
carries. Run via run_probes.py --probe realm_facts_probe (a pristine world copy).

Sections:
  A. the folk of an NPC county: silence when all is well; debt, receivership,
     a riot, the render, the reeves' graft, a crushed rising, a deposition, talk
     of another claim - each when (and only when) it is true; at most 3 lines;
     the wording varies by subject, never one phrase for every mouth
  B. an NPC court: the ruler (his debt, his table, a sacked steward, a rising he
     crushed), his steward (the books), his marshal (deserters), his chaplain
     (hunger, anger); a stranger and the player's own house get nothing here
"""
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))
os.environ.setdefault("SOVEREIGN_NO_LLM", "1")

import kuzu  # noqa: E402
from db import world_paths  # noqa: E402
from db import realm_facts as rf  # noqa: E402
from db import finance_engine as fe  # noqa: E402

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


def rows(conn, q, p=None):
    res = conn.execute(q, p or {})
    out = []
    while res.has_next():
        out.append(res.get_next())
    return out


def pick_count(conn):
    """An NPC Count whose holder holds exactly that one title and whose county
    has a capital: (title id, holder cid, county id)."""
    for tid, hid, cid in rows(
            conn, "MATCH (h:Character)-[:HOLDS_TITLE]->(t:TitleNode {tier: 'Count'})"
                  "-[:CAPITAL_LOCATION]->(c:LocationNode) "
                  "WHERE NOT ('Player' IN h.roles) RETURN t.id, h.id, c.id ORDER BY t.id"):
        if len(rows(conn, "MATCH (h:Character {id: $h})-[:HOLDS_TITLE]->(t:TitleNode) "
                          "RETURN t.id", {"h": hid})) == 1:
            return tid, hid, cid
    return None, None, None


def set_blob(conn, county, **kw):
    r = rows(conn, "MATCH (l:LocationNode {id: $c}) RETURN l.blob", {"c": county})
    blob = json.loads(r[0][0] or "{}") if r else {}
    blob.update(kw)
    conn.execute("MATCH (l:LocationNode {id: $c}) SET l.blob = $b",
                 {"c": county, "b": json.dumps(blob)})


def officer(conn, ruler, role, avoid):
    """Seat a plain adult soul (not the ruler, not the player, no titles) as
    the ruler's `role` on this copy."""
    for (cid,) in rows(conn, "MATCH (c:Character) WHERE NOT ('Player' IN c.roles) "
                             "AND coalesce(c.is_dead, false) = false "
                             "RETURN c.id ORDER BY c.id"):
        if cid == ruler or cid in avoid:
            continue
        if rows(conn, "MATCH (c:Character {id: $c})-[:HOLDS_TITLE]->(t) RETURN t.id",
                {"c": cid}):
            continue
        conn.execute("MATCH (c:Character {id: $c}) SET c.council_of = $r, c.roles = $ro",
                     {"c": cid, "r": ruler, "ro": [role]})
        return cid
    return None


def section_a(conn, tid, hid, county, d):
    print("\nA. the folk of an NPC county")
    day = d.toordinal()
    set_blob(conn, county, corruption=10)
    st = {}
    check("all well: the folk say nothing of how the county is ruled",
          rf.folk_lines(conn, county, "s1", state=st, d=d) == [],
          str(rf.folk_lines(conn, county, "s1", state=st, d=d)))
    st = {"npc_debt": {tid: {"status": "indebted"}}}
    ln = rf.folk_lines(conn, county, "s1", state=st, d=d)
    check("a lord in debt is known (behind with his people's wages)", len(ln) == 1
          and any(w in ln[0] for w in ("wage", "pay")), str(ln))
    st = {"npc_debt": {tid: {"status": "bankrupt"}}}
    ln = rf.folk_lines(conn, county, "s1", state=st, d=d)
    check("a lord in receivership: his unpaid household and the men leaving him are known", len(ln) == 1
          and any(w in ln[0] for w in ("wage", "paid", "pay")), str(ln))
    st = {"flight_until": {county: day + 30}}
    check("a riot lately is known", len(rf.folk_lines(conn, county, "s1", state=st, d=d)) == 1)
    st = {"flight_until": {county: day - 1}}
    check("...and forgotten once its quarter has passed",
          rf.folk_lines(conn, county, "s1", state=st, d=d) == [])
    st = {"tax": {tid: "harsh"}}
    ln_h = rf.folk_lines(conn, county, "s1", state=st, d=d)
    st = {"tax": {tid: "light"}}
    ln_l = rf.folk_lines(conn, county, "s1", state=st, d=d)
    check("a light render is news; a harsh one is left to main's trouble line "
          "(it already carries the render - the live A/B saw it doubled)",
          ln_h == [] and len(ln_l) == 1, f"{ln_h} {ln_l}")
    st = {"npc_debt": {tid: {"status": "bankrupt"}}}
    check("the lord himself hears no folk talk about his own lordship",
          rf.folk_lines(conn, county, hid, state=st, d=d) == [])
    st = {"tax": {tid: "customary"}}
    check("a customary render is not news", rf.folk_lines(conn, county, "s1", state=st, d=d) == [])
    set_blob(conn, county, corruption=rf.GRAFT_HIGH)
    hi = rf.folk_lines(conn, county, "s1", state={}, d=d)
    set_blob(conn, county, corruption=rf.GRAFT_SOME)
    some = rf.folk_lines(conn, county, "s1", state={}, d=d)
    set_blob(conn, county, corruption=rf.GRAFT_SOME - 1)
    none = rf.folk_lines(conn, county, "s1", state={}, d=d)
    check("graft: open theft at the high mark, whispers at the lower, silence below",
          len(hi) == 1 and len(some) == 1 and hi != some and none == [],
          f"{hi} {some} {none}")
    set_blob(conn, county, corruption=10)
    # the wording varies across subjects (no one phrase for every mouth)
    st = {"npc_debt": {tid: {"status": "bankrupt"}}}
    seen = {rf.folk_lines(conn, county, f"subj{i}", state=st, d=d)[0] for i in range(40)}
    check("the same fact is worded several ways across the county's souls",
          len(seen) >= 2, str(seen))
    # risings
    st = {"risings_log": [{"day": day - 20, "kind": "crushed", "ruler": hid,
                           "contender": hid, "tid": tid}]}
    ln = rf.folk_lines(conn, county, "s1", state=st, d=d)
    check("a rising crushed within the year is known", len(ln) == 1 and "put down" in ln[0], str(ln))
    st = {"risings_log": [{"day": day - 400, "kind": "crushed", "ruler": hid,
                           "contender": hid, "tid": tid}]}
    check("...and not after a year", rf.folk_lines(conn, county, "s1", state=st, d=d) == [])
    st = {"risings_log": [{"day": day - 20, "kind": "rising", "ruler": hid, "winner": hid,
                           "tid": "title_elsewhere", "titles": ["title_elsewhere", tid],
                           "new_top": "title_other"}]}
    ln = rf.folk_lines(conn, county, "s1", state=st, d=d)
    check("a deposition is known in every county that changed hands", len(ln) == 1
          and "took the lordship" in ln[0], str(ln))
    st = {"pressure": {tid: {"v": rf.PRESSURE_TALK}}}
    ln = rf.folk_lines(conn, county, "s1", state=st, d=d)
    check("high pressure with no rising: talk of another claim", len(ln) == 1, str(ln))
    st = {"npc_debt": {tid: {"status": "bankrupt"}}, "flight_until": {county: day + 9},
          "tax": {tid: "light"}, "pressure": {tid: {"v": 90}}}
    set_blob(conn, county, corruption=90)
    ln = rf.folk_lines(conn, county, "s1", state=st, d=d)
    check("never more than three lines", len(ln) == 3, str(ln))
    set_blob(conn, county, corruption=10)
    check("an unknown county is silence", rf.folk_lines(conn, "nowhere", "s", state={}, d=d) == [])
    # scarcity v2.6: the lord's table this season
    fe_open = {"npc_ai_log": [{"day": day - 20, "kind": "sinks", "what": "feast", "ruler": hid,
                               "tier": "lavish", "dearth": False}]}
    ln = rf.folk_lines(conn, county, "s1", state=fe_open, d=d)
    check("a great feast the county ate at is common talk for a season",
          len(ln) == 1 and "feast" in ln[0], str(ln))
    fe_old = {"npc_ai_log": [dict(fe_open["npc_ai_log"][0], day=day - 120)]}
    check("...and forgotten after it", rf.folk_lines(conn, county, "s1", state=fe_old, d=d) == [])
    fe_hungry = {"npc_ai_log": [dict(fe_open["npc_ai_log"][0], tier="customary", dearth=True)]}
    ln = rf.folk_lines(conn, county, "s1", state=fe_hungry, d=d)
    check("a feast in the hungry season is remembered against him",
          len(ln) == 1 and "hungry" in ln[0], str(ln))
    fe_plain = {"npc_ai_log": [dict(fe_open["npc_ai_log"][0], tier="customary")]}
    check("a customary feast is not news", rf.folk_lines(conn, county, "s1", state=fe_plain, d=d) == [])


def section_b(conn, tid, hid, county, d):
    print("\nB. an NPC court")
    day = d.toordinal()
    st = {}
    check("a ruler whose house is well says nothing of it",
          rf.court_lines(conn, hid, state=st, d=d) == [], str(rf.court_lines(conn, hid, state=st, d=d)))
    st = {"npc_debt": {tid: {"status": "bankrupt", "deserted": 2, "months_short": 4}},
          "policy": {tid: {"table": "lean"}},
          "npc_ai_log": [{"day": day - 10, "kind": "audit", "ruler": hid,
                          "outcome": "dismissed", "steward": hid}],
          "risings_log": [{"day": day - 30, "kind": "crushed", "ruler": hid,
                           "contender": hid, "tid": tid}]}
    ln = rf.court_lines(conn, hid, state=st, d=d)
    check("the ruler knows his receivership, his lean hall, the steward he sacked, "
          "the rising he crushed (4 lines)", len(ln) == 4
          and any(w in ln[0] for w in ("wage", "paid", "pay")) and "dismissed" in ln[2] and "rising" in ln[3], str(ln))
    set_blob(conn, county, corruption=rf.GRAFT_HIGH)
    ln = rf.court_lines(conn, hid, state={}, d=d)
    check("a ruler of a thieving county finds his dues come in short (not why)",
          len(ln) == 1 and "steal" not in ln[0], str(ln))
    set_blob(conn, county, corruption=10)
    used = {hid}
    stw = officer(conn, hid, "Steward", used)
    used.add(stw)
    mar = officer(conn, hid, "Marshal", used)
    used.add(mar)
    cha = officer(conn, hid, "Chaplain", used)
    check("the fixture seats a steward, a marshal and a chaplain", bool(stw and mar and cha))
    ln = rf.court_lines(conn, stw, state=st, d=d)
    check("his steward knows the books show wages long owed, and the months short",
          len(ln) == 2 and ln[0].startswith("the books:") and any(w in ln[0] for w in ("wage", "paid", "pay")), str(ln))
    check("...and nothing of any skim (a thief's skim is never in his own facts)",
          not any("skim" in x or "rob" in x for x in ln))
    loan = {"npc_debt": {tid: {"status": "solvent", "project_loan": {
        "principal_d": 2000, "rem_d": 1500, "lender_name": "Hugh the merchant", "work": "mill", "missed": 0}}}}
    ln = rf.court_lines(conn, hid, state=loan, d=d)
    check("the ruler knows the loan he took for a work, and from whom (scarcity v2.7)",
          any("borrowed from Hugh the merchant" in x and "mill" in x for x in ln), str(ln))
    ln = rf.court_lines(conn, stw, state=loan, d=d)
    check("his steward's books carry it", any("loan from Hugh the merchant" in x for x in ln), str(ln))
    ln = rf.court_lines(conn, mar, state=st, d=d)
    check("his marshal knows the men gone for want of pay and the unpaid",
          len(ln) == 2 and ln[0].startswith("2 of"), str(ln))
    st2 = {"unrest": {tid: 70}}
    ln = rf.court_lines(conn, cha, state=st2, d=d)
    check("his chaplain knows the anger in the lord's lands", any("anger" in x for x in ln), str(ln))
    pl = rows(conn, "MATCH (c:Character) WHERE 'Player' IN c.roles RETURN c.id ORDER BY c.id")
    if pl:
        check("the player himself gets no court lines here (THE CHEST is his)",
              rf.court_lines(conn, pl[0][0], state=st, d=d) == [])
    stranger = officer(conn, "", "Groom", used)
    if stranger:
        conn.execute("MATCH (c:Character {id: $c}) SET c.council_of = ''", {"c": stranger})
        check("a stranger with no lord and no title gets nothing",
              rf.court_lines(conn, stranger, state=st, d=d) == [])


def main():
    import datetime
    print("realm_facts_probe: macro economy M7")
    db = kuzu.Database(world_paths.db_file())
    conn = kuzu.Connection(db)
    tid, hid, county = pick_count(conn)
    check("an NPC count with one title and a capital county is found", bool(tid), "")
    if tid:
        d = datetime.date(1067, 6, 15)
        section_a(conn, tid, hid, county, d)
        section_b(conn, tid, hid, county, d)
    print(f"\n=== {PASS} passed, {FAIL} failed ===")
    conn.close()
    db.close()
    sys.exit(0 if FAIL == 0 else 1)


if __name__ == "__main__":
    main()
