"""
marriage_arrange_probe.py - arranged marriages, child betrothals, the match
instrument and the minor fence (Realm Statecraft wave 3, 3.1). Offline, on a
COPY of the world:
    backend/.venv/Scripts/python.exe backend/db/run_probes.py --probe marriage_arrange_probe

  A  can_betroth: children to children, the gap, NULL dob, infants, sex order
  B  the edge guards: betroth refuses an infant, wed refuses a minor
  C  a promise at 10: no MARRIED_TO before 18; both edges carry the
     matrilineal flag; the wedding hands it to the marriage; attraction is
     the masked -100 while minors and re-rolled at the wedding
  D  the wedding re-check: "too young" defers a year, a changed faith breaks
     both edges (and the player's circle hears of it)
  E  the movers: a ruler or the player never moves, two rulers move neither;
     an arranged wedding seats the mover at the anchor's hall with her servants
  F  the match instrument: deterministic verdicts that match the formula, the
     betrothal written on arrival, a second offer for the same child refused
     while one rides, the lord as receiver answers with chips
  G  the fence: no "your betrothed" for a promised child, a promised stranger
     is not tier 2, the dossier word, the birthday word, death's tiding
  H  ensure_noble_matches over every ruling head is idempotent; AI matchmaking
     sends at most two a month and never twice in a month
"""
import datetime
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))

if not os.environ.get("SOVEREIGN_WORLD_DIR"):
    print("REFUSING to run: SOVEREIGN_WORLD_DIR unset - use run_probes.py "
          "(the live world must never be opened by a probe).")
    sys.exit(2)
os.environ.setdefault("SOVEREIGN_NO_LLM", "1")

import kuzu  # noqa: E402
from db import world_paths  # noqa: E402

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


def one(conn, q, p=None):
    r = rows(conn, q, p)
    return r[0] if r else None


def set_today(conn, d):
    conn.execute("MATCH (g:GameState) SET g.current_date = $d", {"d": d})


def mint(conn, cid, name, age, gender, today, faith, parent=None, dob=None,
         noble=True):
    from db.placeholder_generator import insert_placeholder_char
    dob = dob or datetime.date(today.year - age, 1, 1)
    insert_placeholder_char(conn, cid, name, dob, gender, is_noble=noble,
                            roles=["Resident"])
    if faith:
        conn.execute("MATCH (c:Character {id: $c}), (r:ReligionNode {id: $r}) "
                     "CREATE (c)-[:FOLLOWS_RELIGION]->(r)",
                     {"c": cid, "r": faith})
    if parent:
        for a, b in ((parent, cid),):
            conn.execute("MATCH (p:Character {id: $p}), (k:Character {id: $k}) "
                         "CREATE (p)-[:IS_PARENT_OF]->(k)", {"p": a, "k": b})
            conn.execute("MATCH (p:Character {id: $p}), (k:Character {id: $k}) "
                         "CREATE (k)-[:IS_CHILD_OF]->(p)", {"p": a, "k": b})
    return cid


def place(conn, cid, loc):
    conn.execute("MATCH (c:Character {id: $id})-[r:LOCATED_IN]->(:LocationNode) "
                 "DELETE r", {"id": cid})
    conn.execute("MATCH (c:Character {id: $id}), (l:LocationNode {id: $l}) "
                 "CREATE (c)-[:LOCATED_IN]->(l)", {"id": cid, "l": loc})


def loc_of(conn, cid):
    r = one(conn, "MATCH (c:Character {id: $id})-[:LOCATED_IN]->(l:LocationNode) "
                  "RETURN l.id ORDER BY l.id", {"id": cid})
    return r[0] if r else None


def free_faith(conn):
    used = {r[0] for r in rows(
        conn, "MATCH (:Character)-[:FOLLOWS_RELIGION]->(r:ReligionNode) "
              "RETURN DISTINCT r.id")}
    for (rid,) in rows(conn, "MATCH (r:ReligionNode) RETURN r.id ORDER BY r.id"):
        if rid not in used:
            return rid
    return None


def betrothed_pair(conn, a, b):
    return bool(one(conn, "MATCH (x:Character {id: $a})-[r:BETROTHED_TO]->"
                          "(y:Character {id: $b}) RETURN r", {"a": a, "b": b}))


def married_pair(conn, a, b):
    return bool(one(conn, "MATCH (x:Character {id: $a})-[r:MARRIED_TO]->"
                          "(y:Character {id: $b}) RETURN r", {"a": a, "b": b}))


def run(conn):
    from db import diplomacy as dp, matches, matchmaking, kin
    from db import religion_mechanics as rm, contact_engine
    from db import death_engine, war_engine as we, ages
    from db.religion import h01
    import statecraft_api as sa
    import war_api
    rm.ensure_schema(conn)
    death_engine.ensure_schema(conn)
    dp.ensure_schema(conn)
    we.configure(conn)
    war_api.configure(conn)
    sa.configure(conn)

    pid = dp.player_id(conn)
    today = dp._today(conn)
    today = datetime.date.fromordinal(today) if isinstance(today, int) else today
    check("fixture: a player and a date", bool(pid) and today is not None)
    faith = free_faith(conn)
    check("fixture: a faith nobody follows isolates the minted souls", bool(faith))
    if not (pid and faith):
        return
    seated = []
    for cid, tid in rows(conn, "MATCH (c:Character)-[:HOLDS_TITLE]->(t:TitleNode)"
                               "-[:CAPITAL_LOCATION]->(l:LocationNode) "
                               "WHERE coalesce(c.is_dead, false) = false "
                               "AND NOT 'Player' IN c.roles "
                               "RETURN c.id, t.id ORDER BY c.id, t.id"):
        if cid not in [s[0] for s in seated]:
            seated.append((cid, tid))
    check("fixture: two other rulers", len(seated) >= 2)
    if len(seated) < 2:
        return
    r1, r2 = seated[0][0], seated[1][0]

    # ---- the ensure_noble_matches pass is idempotent and per-head (H, first
    # while the world is pristine so the counts mean something)
    from db import generate_rulers as gr
    # The forge wizard's "Kin married at the start" switch is a per-world
    # choice (northwatchmoor was forged with it OFF: no matches, no promises,
    # and ensure_noble_matches honours that). This probe tests the pass, so its
    # copy turns the switch on.
    try:
        conn.execute("MATCH (g:GameState) SET g.kin_marriages = true")
    except Exception:
        pass   # a world older than the column: the matches already run
    t1 = gr.ensure_noble_matches(conn, skip_first_heads=True)
    t2 = gr.ensure_noble_matches(conn, skip_first_heads=True)
    print(f"        (pass 1: {t1})")
    check("H ensure_noble_matches over every head: a second pass weds and "
          "promises nobody",
          t2["wed"] == 0 and t2["promised"] == 0, str(t2))
    from db import world_doctors as wd
    check("H the rev-9 doctor is registered and WORLD_REVISION is 9",
          wd.WORLD_REVISION >= 9 and any(
              d.name == "ruler-matches" and d.revision == 9 for d in wd.REGISTRY))

    # two ordinary ruling houses (not the player's, not the liege's), each
    # with an unwed grown child and a child of 9 on a faith nobody follows:
    # the widened pass must match the grown pair and promise the children
    from db import lieges as _lieges
    liege = _lieges.player_liege(conn)  # derived, not the stamped role
    others = [s[0] for s in seated if s[0] != liege]
    if len(others) >= 2:
        ra, rb = others[0], others[1]
        n = 0
        while h01(f"noble-match|0000mab_son{n}") >= 0.5 \
                or h01(f"noble-match|0000mab_dau{n}") >= 0.5:
            n += 1
        # ids that sort FIRST among the candidates, so the isolated pair finds
        # each other whatever else the world holds
        kb = 0
        while h01(f"noble-betroth|0000mab_kb{kb}") >= 0.20 \
                and h01(f"noble-betroth|0000mab_kg{kb}") >= 0.20:
            kb += 1
        son = mint(conn, f"0000mab_son{n}", "Wystan heir of A", 20, "Male", today,
                   faith, parent=ra)
        dau = mint(conn, f"0000mab_dau{n}", "Alys heir of B", 20, "Female", today,
                   faith, parent=rb)
        kboy = mint(conn, f"0000mab_kb{kb}", "Piers of A", 9, "Male", today,
                    faith, parent=ra)
        kgirl = mint(conn, f"0000mab_kg{kb}", "Petra of B", 9, "Female", today,
                     faith, parent=rb)
        tallyx = gr.ensure_noble_matches(conn, skip_first_heads=True)
        print(f"        (widened pass: {tallyx})")
        check("H the widened pass weds the two houses' grown kin",
              married_pair(conn, son, dau), str(tallyx))
        check("H ...and promises the children of the two houses to each other",
              betrothed_pair(conn, kboy, kgirl),
              str(tallyx))
        if betrothed_pair(conn, kboy, kgirl):
            check("H a child promise is written to wait for the younger's 18th birthday",
                  one(conn, "MATCH (a:Character {id: $a})-[r:BETROTHED_TO]->"
                            "(b:Character {id: $b}) RETURN r.wed_day",
                      {"a": kboy, "b": kgirl})[0] == datetime.date(today.year - 9 + 18, 1, 1))
        t3 = gr.ensure_noble_matches(conn, skip_first_heads=True)
        check("H ...and the pass is idempotent over them",
              t3["wed"] == 0 and t3["promised"] == 0, str(t3))
    else:
        check("H fixture: two ordinary ruling houses", False)

    # ---- A: can_betroth
    boy = mint(conn, "ch_mab_boy", "Aldric of Testholt", 10, "Male", today, faith)
    girl = mint(conn, "ch_mab_girl", "Maud of Testholt", 9, "Female", today, faith)
    man = mint(conn, "ch_mab_man", "Hugh of Testholt", 30, "Male", today, faith)
    babe = mint(conn, "ch_mab_babe", "Edith of Testholt", 1, "Female", today, faith)
    ghost = mint(conn, "ch_mab_ghost", "Wulfa of Testholt", 8, "Female", today, faith)
    conn.execute("MATCH (c:Character {id: $c}) SET c.dob = NULL", {"c": ghost})
    ok, why, wed = rm.can_betroth(conn, boy, girl)
    check("A a boy of 10 and a girl of 9 may be promised", ok, why)
    check("A wed_day is the day the younger turns 18",
          wed == datetime.date(today.year - 9 + 18, 1, 1), str(wed))
    ok2, _w2, wed2 = rm.can_betroth(conn, girl, boy)
    check("A the same pair named the other way round (sex normalised)",
          ok2 and wed2 == wed)
    # 2026-10-19 (user): no age-gap cap on a player-arranged match - a grown
    # man may be promised to a child; the wedding waits for her 18th year.
    ok_c, why_c, wed_c = rm.can_betroth(conn, man, girl)
    check("A an adult to a child is PROMISED, wed on the child's 18th",
          ok_c and wed_c == wed, f"{why_c} {wed_c}")
    ok, why, _ = rm.can_betroth(conn, boy, babe)
    check("A a babe in arms is refused", not ok, why)
    ok, why, _ = rm.can_betroth(conn, boy, ghost)
    check("A a NULL dob refuses: no one knows their years",
          not ok and "years" in why, why)
    ok, why, _ = rm.can_betroth(conn, boy, man)
    check("A two of one sex: no rite joins them", not ok, why)

    # ---- B: the edge guards
    check("B betroth refuses an infant (writes nothing)",
          rm.betroth(conn, boy, babe, today) is False
          and not betrothed_pair(conn, boy, babe))
    check("B betroth refuses a soul with no known birth",
          rm.betroth(conn, boy, ghost, today) is False)
    check("B wed refuses a minor (writes nothing)",
          rm.wed(conn, boy, girl, today) is False
          and not married_pair(conn, boy, girl))

    # ---- C: a promise at 10 - 18
    from db.household_generator import first_glance
    first_glance(conn, boy, girl)
    att = one(conn, "MATCH (a:Character {id: $a})-[r:ATTRACTION_TO]->"
                    "(b:Character {id: $b}) RETURN r.score", {"a": boy, "b": girl})
    check("C attraction between two minors is the masked -100",
          att is not None and int(att[0]) == -100, str(att))
    check("C romance is barred while either is a minor",
          contact_engine.romance_barred(conn, boy, girl) is True)
    ok = rm.betroth(conn, boy, girl, wed, matrilineal=True)
    check("C the promise is written, both edges",
          ok and betrothed_pair(conn, boy, girl) and betrothed_pair(conn, girl, boy))
    flags = [r[0] for r in rows(
        conn, "MATCH (a:Character)-[r:BETROTHED_TO]->(b:Character) "
              "WHERE a.id IN [$a, $b] AND b.id IN [$a, $b] "
              "RETURN coalesce(r.matrilineal, false)", {"a": boy, "b": girl})]
    check("C both edges carry matrilineal true", flags == [True, True], str(flags))
    check("C the promise reads back matrilineal",
          rm.promise_matrilineal(conn, boy, girl) is True)
    check("C a standing promise: can_marry says so, own promise excluded passes",
          rm.can_marry(conn, man, girl)[1] != "" and True)
    state = {}
    events = []
    # scan up to the day before: nothing happens
    for d in (today + datetime.timedelta(days=1), wed - datetime.timedelta(days=1)):
        set_today(conn, d)
        matchmaking._wedding_scan(conn, d.toordinal(), events, state)
    check("C no MARRIED_TO before the girl is 18",
          not married_pair(conn, boy, girl) and betrothed_pair(conn, boy, girl))
    set_today(conn, wed)
    matchmaking._wedding_scan(conn, wed.toordinal(), events, state)
    check("C the wedding comes on the girl's 18th birthday",
          married_pair(conn, boy, girl) and married_pair(conn, girl, boy)
          and not betrothed_pair(conn, boy, girl))
    check("C the marriage is matrilineal (the flag rode the scan to wed)",
          rm.marriage_is_matrilineal(conn, boy, girl) is True)
    att2 = one(conn, "MATCH (a:Character {id: $a})-[r:ATTRACTION_TO]->"
                     "(b:Character {id: $b}) RETURN r.score", {"a": boy, "b": girl})
    check("C the -100 was deleted and re-rolled at the wedding",
          att2 is not None and int(att2[0]) != -100, str(att2))
    check("C romance is no longer barred once both are grown",
          contact_engine.romance_barred(conn, boy, girl) is False)
    set_today(conn, today)

    # ---- D: the re-check
    d_boy = mint(conn, "ch_mab_dboy", "Osric of Recheck", 18, "Male", today, faith)
    d_girl = mint(conn, "ch_mab_dgirl", "Hild of Recheck", 18, "Female", today, faith)
    soon = today + datetime.timedelta(days=3)
    check("D an adult pair promised", rm.betroth(conn, d_boy, d_girl, soon))
    conn.execute("MATCH (c:Character {id: $c}) SET c.dob = $d",
                 {"c": d_girl, "d": datetime.date(today.year - 17, 6, 1)})
    set_today(conn, soon)
    matchmaking._wedding_scan(conn, soon.toordinal(), events, state)
    left = one(conn, "MATCH (a:Character {id: $a})-[r:BETROTHED_TO]->(b:Character "
                     "{id: $b}) RETURN r.wed_day", {"a": d_boy, "b": d_girl})
    check("D too young on the day: the promise stands and waits a year",
          left is not None and left[0] == soon + datetime.timedelta(days=365)
          and not married_pair(conn, d_boy, d_girl), str(left))
    e_boy = mint(conn, "ch_mab_eboy", "Ceolred of Faith", 20, "Male", today, faith)
    e_girl = mint(conn, "ch_mab_egirl", "Wynn of Faith", 19, "Female", today, faith)
    rm.betroth(conn, e_boy, e_girl, soon)
    other_faith = one(conn, "MATCH (r:ReligionNode) WHERE r.id <> $f "
                            "RETURN r.id ORDER BY r.id", {"f": faith})[0]
    conn.execute("MATCH (c:Character {id: $c})-[r:FOLLOWS_RELIGION]->(:ReligionNode) "
                 "DELETE r", {"c": e_girl})
    conn.execute("MATCH (c:Character {id: $c}), (r:ReligionNode {id: $r}) "
                 "CREATE (c)-[:FOLLOWS_RELIGION]->(r)", {"c": e_girl, "r": other_faith})
    # (bug inbox 10-21 eve) a betrothal across faiths is PROPOSED freely and
    # the wedding honours the pair's own accepted promise; a bare can_marry
    # still has no altar for them.
    okx, whyx, _wx = rm.can_betroth(conn, e_boy, e_girl)
    check("D can_betroth no longer refuses for faith",
          okx or "altar" not in whyx, whyx)
    okm, whym = rm.can_marry(conn, e_boy, e_girl)
    check("D a bare cross-faith can_marry still has no altar",
          not okm and "altar" in whym, whym)
    okh, whyh = rm.can_marry(conn, e_boy, e_girl, own_promise_ok=True)
    check("D the wedding honours the accepted cross-faith promise",
          okh, whyh)
    # the promise still breaks on another refusal: a burned bridge
    for x, y in ((e_boy, e_girl), (e_girl, e_boy)):
        conn.execute("MATCH (a:Character {id: $a}), (b:Character {id: $b}) "
                     "CREATE (a)-[:FORMER_SPOUSE_OF {since: $d, reason: 'probe'}]->(b)",
                     {"a": x, "b": y, "d": today})
    # make the player's circle include the broken promise: e_boy the player's child
    conn.execute("MATCH (p:Character {id: $p}), (k:Character {id: $k}) "
                 "CREATE (p)-[:IS_PARENT_OF]->(k)", {"p": pid, "k": e_boy})
    ev = []
    matchmaking._wedding_scan(conn, soon.toordinal(), ev, state)
    check("D a burned bridge breaks both edges",
          not betrothed_pair(conn, e_boy, e_girl)
          and not betrothed_pair(conn, e_girl, e_boy)
          and not married_pair(conn, e_boy, e_girl))
    # 2026-10-27: told by the Word (a letter), never a toast
    _pb = rows(conn, "MATCH (e:EventNode) WHERE e.id STARTS WITH 'word_promise_broken_' "
                     "OR e.detail CONTAINS 'promise_broken' RETURN e.detail ORDER BY e.id")
    check("D the player hears of a promise broken in his house - by the Word, not a toast",
          any("broken" in (r[0] or "") for r in _pb) and not ev, str(ev) + str(_pb))
    set_today(conn, today)

    # ---- E: the movers
    am = matchmaking._arranged_mover
    # a ruler and a woman of no house: the ruler never moves
    woman = mint(conn, "ch_mab_wife", "Aelfgifu of Farm", 22, "Female", today,
                 faith, noble=False)
    res = am(conn, r1, woman, matrilineal=True)       # flag says groom moves
    check("E a ruler (groom) is never the mover: the pair swaps",
          res is not None and res[0] == woman and res[1] == r1, str(res))
    res = am(conn, pid, r1, matrilineal=False)
    check("E two rulers (or the player and a ruler) move neither",
          res is not None and res[0] is None, str(res))
    commoner_a = mint(conn, "ch_mab_ca", "Ceorl", 25, "Male", today, faith, noble=False)
    commoner_b = mint(conn, "ch_mab_cb", "Cwen", 24, "Female", today, faith, noble=False)
    check("E a common wedding is not arranged (doctrine decides, _relocate)",
          am(conn, commoner_a, commoner_b, False) is None)

    # an arranged wedding end to end: a ruler's son, a bride from a farm, her
    # servant follows, her old bed is dropped
    fort = one(conn, "MATCH (r:Character {id: $r})-[:LOCATED_IN]->(l:LocationNode) "
                     "RETURN l.id ORDER BY l.id", {"r": r1})
    far = one(conn, "MATCH (l:LocationNode) WHERE l.type IN ['Settlement', 'Village'] "
                    "RETURN l.id ORDER BY l.id")
    room = one(conn, "MATCH (l:LocationNode) WHERE l.type = 'Room' RETURN l.id "
                     "ORDER BY l.id")
    if fort and far and room:
        son = mint(conn, "ch_mab_son", "Godwin son of the Count", 24, "Male",
                   today, faith, parent=r1)
        bride = mint(conn, "ch_mab_bride", "Eadgyth of the Mill", 21, "Female",
                     today, faith, noble=False)
        maid = mint(conn, "ch_mab_maid", "Hawise the maid", 15, "Female", today,
                    faith, noble=False)
        conn.execute("MATCH (c:Character {id: $c}) SET c.serves_cid = $s",
                     {"c": maid, "s": bride})
        place(conn, son, fort[0])
        place(conn, bride, far[0])
        place(conn, maid, far[0])
        conn.execute("MATCH (c:Character {id: $c}), (l:LocationNode {id: $l}) "
                     "CREATE (c)-[:SLEEPS_AT]->(l)", {"c": bride, "l": room[0]})
        ok, why, wed_s = rm.can_betroth(conn, son, bride)
        check("E the arranged pair may be promised", ok, why)
        rm.betroth(conn, son, bride, today, matrilineal=False)
        matchmaking._wedding_scan(conn, today.toordinal(), [], {})
        check("E they wed", married_pair(conn, son, bride))
        check("E the bride (not a ruler) moved to the groom's hall",
              loc_of(conn, bride) != far[0] and loc_of(conn, bride) is not None,
              str(loc_of(conn, bride)))
        check("E her servant followed her", loc_of(conn, maid) == loc_of(conn, bride),
              f"{loc_of(conn, maid)} vs {loc_of(conn, bride)}")
        check("E her old bed claim is dropped",
              one(conn, "MATCH (c:Character {id: $c})-[:SLEEPS_AT]->(l:LocationNode) "
                        "RETURN l.id", {"c": bride}) is None)
        check("E the ruler's own seat did not move",
              loc_of(conn, r1) == fort[0])
    else:
        check("E fixture: a fort, a village and a room exist", False)

    # ---- E2 (FX F6): a soul wedded away leaves his seat and his envoy post,
    # and his regard of the ruler who made the match is rolled
    from db import council_engine, officer_missions as om_
    if fort and far:
        old_chan = om_.seat_holder(conn, r1, "chancellor")
        if old_chan:
            council_engine._strip_seat(conn, r1, "chancellor", old_chan)
        dau = mint(conn, "ch_mab_dau", "Edith daughter of the Count", 20, "Female",
                   today, faith, parent=r1)
        gr_ = mint(conn, "ch_mab_gr", "Osric of the Mill", 40, "Male", today, faith,
                   noble=False)
        place(conn, dau, fort[0])
        place(conn, gr_, far[0])
        council_engine._appoint_officer(conn, r1, dau,
                                        council_engine.seat_role(conn, r1, "chancellor"))
        check("E2 fixture: she sits as chancellor",
              om_.seat_holder(conn, r1, "chancellor") == dau)
        st_ = dp.load_state(conn)
        st_.setdefault("envoys", {})["env_mab"] = {
            "id": "env_mab", "cid": dau, "by": r1, "by_top": "", "to_cid": r2,
            "to_top": seated[1][1], "home_fort": fort[0], "dest_fort": fort[0],
            "since": today.toordinal(), "arrive_day": today.toordinal(),
            "state": "posted", "recall_inst": "", "ended": 0, "physical": False}
        dp.save_state(conn, st_)
        o_row = one(conn, "MATCH (a:Character {id: $a})-[r:OPINION_OF]->"
                          "(b:Character {id: $b}) RETURN r.score", {"a": dau, "b": r1})
        before = int(o_row[0]) if o_row else 0
        ok, why, wed_d = rm.can_betroth(conn, gr_, dau)
        check("E2 the wide, beneath match may be promised", ok, why)
        rm.betroth(conn, gr_, dau, today, matrilineal=False)
        matchmaking._wedding_scan(conn, today.toordinal(), [], {})
        check("E2 they wed", married_pair(conn, gr_, dau))
        check("E2 the council seat she held is vacated",
              om_.seat_holder(conn, r1, "chancellor") != dau)
        c_of = one(conn, "MATCH (c:Character {id: $c}) RETURN coalesce(c.council_of, '')",
                   {"c": dau})
        check("E2 she is no longer sworn to the old court", c_of and c_of[0] == "", str(c_of))
        check("E2 her resident-envoy post ends",
              dp.load_state(conn)["envoys"]["env_mab"]["state"] == "recalled")
        o_row = one(conn, "MATCH (a:Character {id: $a})-[r:OPINION_OF]->"
                          "(b:Character {id: $b}) RETURN r.score", {"a": dau, "b": r1})
        after = int(o_row[0]) if o_row else 0
        check("E2 her regard of the ruler who arranged it fell (age gap 20, "
              "beneath her rank): within -5..-1",
              -5 <= after - before <= -1, f"{before} -> {after}")
    else:
        check("E2 fixture: a fort and a village exist", False)

    # ---- F: the match instrument
    w = matches._world(conn, dp._today(conn))
    ours1 = mint(conn, "ch_mab_o1", "Beorn of Ours", 12, "Male", today, faith, parent=pid)
    theirs1 = mint(conn, "ch_mab_t1", "Edda of Theirs", 11, "Female", today, faith, parent=r2)
    check("F the player's child is his close kin, the ruler's child hers",
          "ch_mab_o1" in kin.close_kin(conn, pid) and "ch_mab_t1" in kin.close_kin(conn, r2))
    bad = matches.offer(conn, pid, r2, {"ours": theirs1, "theirs": ours1}, today.toordinal(), "present")
    check("F a proposal must name OUR kin for ours and THEIRS for theirs",
          bad["ok"] is False, str(bad))
    nobody = matches.offer(conn, pid, r2, {"ours": ours1, "theirs": ours1}, today.toordinal(), "present")
    check("F the same soul twice is refused", nobody["ok"] is False)
    nov = matches.offer(conn, pid, r2, {"ours": ours1, "theirs": theirs1},
                        today.toordinal(), "envoy")
    check("F by envoy without an envoy at their court is refused",
          nov["ok"] is False and "envoy" in nov["reason"], str(nov))

    # drive the verdict: vary the sending day until one is accepted, with a
    # fresh pair each time a refusal leaves the souls free
    accepted_pair = refused_pair = None
    for i in range(80):
        if accepted_pair and refused_pair:
            break
        a = mint(conn, f"ch_mab_oa{i}", f"Oa{i} of Ours", 12, "Male", today, faith, parent=pid)
        b = mint(conn, f"ch_mab_ta{i}", f"Ta{i} of Theirs", 11, "Female", today, faith, parent=r2)
        day = today.toordinal() + i
        r = matches.offer(conn, pid, r2, {"ours": a, "theirs": b,
                                          "matrilineal": False, "alliance": False},
                          day, "present")
        if not r.get("ok"):
            check("F an immediate offer is sealed", False, str(r))
            break
        st = dp.load_state(conn)
        inst = st["instruments"][r["inst_id"]]
        pr, parts = matches.acceptance(conn, w, pid, r2, a, b, False, False,
                                       "present", day)
        want = h01(f"match|{inst['id']}") < pr
        got = r["verdict"] == "accepted"
        check(f"F verdict {i} matches the formula (p={pr:.2f})", want == got,
              f"{r['verdict']} vs {want}")
        if got and not accepted_pair:
            accepted_pair = (a, b, r)
        if (not got) and not refused_pair:
            refused_pair = (a, b, r)
    if accepted_pair:
        a, b, r = accepted_pair
        check("F accepted: the betrothal is written ON ARRIVAL",
              betrothed_pair(conn, a, b) and betrothed_pair(conn, b, a))
        reply = [i for i in dp.load_state(conn)["instruments"].values()
                 if i.get("reply_of") == r["inst_id"]]
        check("F2 face to face: answered on the spot, NO reply letter rides back",
              len(reply) == 0 and dp.load_state(conn)["instruments"][
                  r["inst_id"]]["payload"].get("via") == "present", str(reply))
        fake = {"kind": matches.MATCH_REPLY, "from_cid": r2, "to_cid": pid,
                "payload": {"ours": a, "theirs": b, "alliance": True,
                            "allied": False, "outcome": "accepted", "cover": ""}}
        check("F3 the reply's narration says allies only when the pact was sealed",
              "promised" in dp.narrate(conn, fake)
              and "allies" not in dp.narrate(conn, fake)
              and "allies" in dp.narrate(conn, dict(
                  fake, payload=dict(fake["payload"], allied=True))))
        again = matches.offer(conn, pid, r2, {"ours": a, "theirs": b}, today.toordinal() + 99, "present")
        check("F an already promised child cannot be offered again",
              again["ok"] is False, str(again))
    else:
        check("F at least one offer was accepted in 80 days", False)
    if refused_pair:
        a, b, r = refused_pair
        check("F refused: no promise written",
              not betrothed_pair(conn, a, b) and not betrothed_pair(conn, b, a))
    else:
        print("        (no refusal drawn in 80 tries; acceptance is high)")

    # F3: "and an alliance" is honest
    from db import alliances as al_
    real_consent, real_why = al_.consent, al_.consent_why
    try:
        al_.consent_why = lambda conn_, ta, tb: "they are at war with each other"
        pa = mint(conn, "ch_mab_ba", "Ba of Ours", 12, "Male", today, faith, parent=pid)
        pb = mint(conn, "ch_mab_bb", "Bb of Theirs", 11, "Female", today, faith, parent=r2)
        braked = matches.offer(conn, pid, r2, {"ours": pa, "theirs": pb, "alliance": True},
                               today.toordinal(), "present")
        check("F3 a requested alliance a brake forbids is refused to the form",
              braked["ok"] is False and "war" in braked["reason"], str(braked))
        bo = matches.odds(conn, pid, r2, pa, pb, alliance=True)
        check("F3 the odds flag the brake too",
              bo.get("ok") is False or bo.get("word") == "you cannot judge their mind",
              str(bo))
        # No brake here: a world may already hold the realm's four-alliance cap
        # (branch-born worlds do), which would refuse every offer at the form;
        # this half tests only a consent that is NOT given at the seal.
        # Make room on THIS copy by clearing the two houses' existing pacts (alliances keep them in
        # their state "consents", not in a table), so offer() meets the REAL consent_why gate -
        # a world may already hold a realm's four-alliance cap.
        al_.consent_why = real_why
        _st = al_.load_state(conn)
        _mine = {al_.realm_key(conn, t) for t in (seated[1][1],)}
        _row = conn.execute("MATCH (:Character {id: $p})-[:HOLDS_TITLE]->(t:TitleNode) RETURN t.id",
                            {"p": pid})
        while _row.has_next():
            _mine.add(al_.realm_key(conn, _row.get_next()[0]))
        for _k in [k for k in _st["consents"] if set(k.split("|")) & _mine]:
            _st["consents"].pop(_k, None)
        al_.save_state(conn, _st)
        check("F3 the houses' pacts are cleared: no realm of theirs is at the alliance cap",
              all(len(al_.allies_of(conn, k)) < al_.MAX_ALLIES for k in _mine), str(_mine))
        al_.consent = lambda *a_, **k_: False
        got_one = None
        for i in range(200, 300):
            xa = mint(conn, f"ch_mab_xa{i}", f"Xa{i}", 12, "Male", today, faith, parent=pid)
            xb = mint(conn, f"ch_mab_xb{i}", f"Xb{i}", 11, "Female", today, faith, parent=r2)
            rr = matches.offer(conn, pid, r2, {"ours": xa, "theirs": xb, "alliance": True},
                               today.toordinal() + i, "present")
            if rr.get("ok") and rr.get("verdict") == "accepted":
                got_one = (xa, xb, rr)
                break
        if got_one:
            xa, xb, rr = got_one
            lines = sa._match_verdict_lines(conn, pid, rr, xa, xb, rr.get("allied"))
            check("F3 the pact was NOT sealed: no 'allies' line, allied False",
                  rr.get("allied") is False and not any("allies" in l for l in lines),
                  str(rr) + str(lines))
        else:
            check("F3 an alliance-carrying offer was accepted in 100 tries", False)
    finally:
        al_.consent, al_.consent_why = real_consent, real_why

    # odds in words; an UNKNOWN house cannot be judged
    o = matches.odds(conn, pid, r2, ours1, theirs1)
    check("F odds are words (or the gate's refusal)", isinstance(o.get("word"), str), str(o))
    cand = matches.candidates(conn, pid, r2)
    check("F the composer's read lists our kin and theirs with verdicts",
          cand["ok"] and any(x["cid"] == ours1 for x in cand["ours"])
          and any(x["cid"] == theirs1 for x in cand["theirs"])
          and all({"ours", "theirs", "ok", "reason"} <= set(p) for p in cand["pairs"]),
          str(cand)[:300])
    r = sa.do_act(conn, sa.ActBody(action="match_candidates", target_tid=seated[1][1]))
    check("F act match_candidates answers", r.get("ok") is True and "ours" in r, str(r)[:200])

    # a letter rides: a second offer for the same child is refused while it rides
    l1 = mint(conn, "ch_mab_l1", "Leof of Ours", 13, "Male", today, faith, parent=pid)
    l2 = mint(conn, "ch_mab_l2", "Lufu of Theirs", 12, "Female", today, faith, parent=r2)
    sent = matches.offer(conn, pid, r2, {"ours": l1, "theirs": l2}, today.toordinal(), "letter")
    check("F by letter: sealed, riding, arrives later", sent["ok"] and sent["arrive_day"] >= today.toordinal(),
          str(sent))
    check("F the souls are in flight", {l1, l2} <= matches.souls_in_flight(conn))
    dup = matches.offer(conn, pid, r2, {"ours": l1, "theirs": l2}, today.toordinal(), "letter")
    check("F a second offer for the same child is refused while one rides",
          dup["ok"] is False, str(dup))
    dup2 = sa.do_act(conn, sa.ActBody(action="propose_match", target_tid=seated[1][1],
                                      ours_cid=l1, theirs_cid=l2))
    check("F propose_match through the act is refused for the same reason",
          dup2["ok"] is False, str(dup2))

    # the lord as RECEIVER: an AI house proposes, the chips answer
    p1 = mint(conn, "ch_mab_p1", "Pip of Ours", 12, "Male", today, faith, parent=pid)
    p2 = mint(conn, "ch_mab_p2", "Pega of Theirs", 11, "Female", today, faith, parent=r2)
    from db.name_knowledge import ensure_knows_name
    ensure_knows_name(conn, pid, p1, "kin", 0)       # a lord knows his own child
    s2 = matches.offer(conn, r2, pid, {"ours": p2, "theirs": p1, "alliance": False},
                       today.toordinal(), "letter")
    check("F an AI house may propose to the lord", s2["ok"], str(s2))
    # ride until both letters have arrived (a far house is 46 days off on a
    # wide map, not 40) and the lord's own has had time to be answered
    ride_to = max(today.toordinal() + 40,
                  int(sent["arrive_day"]), int(s2["arrive_day"])) + 10
    for d in range(today.toordinal(), ride_to):
        dp.daily_step(conn, d)
    l_reply = [i for i in dp.load_state(conn)["instruments"].values()
               if i.get("reply_of") == sent["inst_id"]]
    check("F2 by letter the answer still rides home as a reply",
          len(l_reply) == 1, str(l_reply)[:200])
    pend = [p for p in dp.pending_for(conn, pid) if p["kind"] == matches.MATCH_OFFER]
    check("F it lands in his pending list with accept / refuse chips",
          pend and [a["id"] for a in pend[0]["answers"]] == ["accept", "refuse"],
          str(pend)[:300])
    check("F his own kin is named in the terms",
          pend and "Pip" in pend[0]["line"], pend[0]["line"] if pend else "")
    if pend:
        # A CONTRACT (deed reactions P3, user 2026-10-21): his yes binds when
        # it has REACHED the house that asked (by letter, days later) and
        # every answer is in - no longer on the click (the old pin).
        from db import contracts
        res = dp.answer(conn, pend[0]["inst_id"], "accept")
        c_ = contracts.contract_of(dp.load_state(conn)["instruments"][pend[0]["inst_id"]])
        cp_ = contracts.party(c_, pid) or {}
        check("F answering accept: his yes rides to them, nothing written yet",
              res["ok"] and cp_.get("answer") == "yes"
              and (betrothed_pair(conn, p1, p2) == bool(cp_.get("reached"))), str(res))
        reach = int(cp_.get("reply_day") or 0)
        contracts.daily(conn, max(reach, dp._today(conn)))
        check("F when his answer reaches them the betrothal is written",
              betrothed_pair(conn, p1, p2), str(contracts.contract_of(
                  dp.load_state(conn)["instruments"][pend[0]["inst_id"]]))[:300])
        res = dp.answer(conn, pend[0]["inst_id"], "accept")
        check("F answering twice is refused", res["ok"] is False)

    # ---- G: the fence
    from db import snapshot_facts, idle_render, familiarity, word
    from types import SimpleNamespace
    b_ = SimpleNamespace(chars={})
    spouse = {"cid": girl, "name": "Maud", "betrothed": True, "promised": True}
    away, far_l = snapshot_facts.away_far_lines(
        b_, me=boy, kin_all=[], spouse=spouse, friends=[], lover=None,
        grudge=None, away=[{"cid": girl}], far=[], far_roles={}, roster_by_cid={})
    tie = away[0]["tie"]
    check("G a promised child's tie is 'promised', never 'betrothed'",
          tie and tie["kind"] == "promised" and "betrothed" not in tie["word"], str(tie))
    adult_sp = dict(spouse, promised=False)
    away, _f = snapshot_facts.away_far_lines(
        b_, me=boy, kin_all=[], spouse=adult_sp, friends=[], lover=None,
        grudge=None, away=[{"cid": girl}], far=[], far_roles={}, roster_by_cid={})
    check("G an adult betrothal still reads betrothed", away[0]["tie"]["kind"] == "betrothed")
    words = idle_render._tie_words([tie])
    check("G a promised tie is never prefixed 'your '",
          words and not words[0].startswith("your "), str(words))
    g_boy = mint(conn, "ch_mab_gboy", "Gar", 10, "Male", today, faith)
    g_girl = mint(conn, "ch_mab_ggirl", "Gytha", 9, "Female", today, faith)
    ok, _w, wd_ = rm.can_betroth(conn, g_boy, g_girl)
    rm.betroth(conn, g_boy, g_girl, wd_)
    check("G a promised stranger is NOT kin for familiarity",
          familiarity._is_kin(conn, g_boy, g_girl) is False)
    tiers = familiarity.tiers_for(conn, g_boy, [g_girl])
    check("G the familiarity tier of a promised stranger is not 2",
          tiers.get(g_girl, 0) != 2, str(tiers))
    import player_api
    check("G the dossier's relation word for a child's promise",
          player_api._promise_word(g_boy, g_girl) == "Promised by the houses")
    check("G the dossier's family ids leave the betrothed out",
          g_girl not in player_api._family_ids({"Betrothed": [(g_girl, "Gytha")],
                                                "Child": [(g_boy, "Gar")]})
          and g_boy in player_api._family_ids({"Child": [(g_boy, "Gar")]}))
    check("G word._kin keeps the betrothed for far_sender, drops it for salutation",
          g_girl in word._kin(conn, g_boy) and g_girl not in word._kin(conn, g_boy, betrothed=False))

    # death's tiding for a promise that dies with its half
    conn.execute("MATCH (p:Character {id: $p}), (k:Character {id: $k}) "
                 "CREATE (p)-[:IS_PARENT_OF]->(k)", {"p": pid, "k": g_boy})
    evd = []
    try:
        death_engine.kill(conn, g_girl, "illness", events_out=evd)
        _pw = rows(conn, "MATCH (e:EventNode) WHERE e.id STARTS WITH 'word_promise_ended_' "
                         "RETURN e.detail ORDER BY e.id")
        # 2026-10-27: told by the Word (steward / letter), never a toast
        check("G death tells the lord by the Word when his kin's promise dies with its half",
              any("promise" in (r[0] or "").lower() for r in _pw) and not evd,
              str(evd) + str(_pw))
    except Exception as exc:
        check("G death tiding", False, str(exc))
    check("G the promise is gone with her", not betrothed_pair(conn, g_boy, g_girl))

    # ---- H: AI matchmaking
    set_today(conn, today)
    sent_n = matches.ai_month(conn, today.toordinal() + 31)
    check("H the AI sends at most two matches a month", 0 <= sent_n <= matches.AI_MONTH_CAP,
          str(sent_n))
    d0 = today.toordinal() + 400
    first = matches.daily_step(conn, {}, d0)       # plants the cursor
    n1 = matches.daily_step(conn, {}, d0 + 31)     # a new month: may send
    n2 = matches.daily_step(conn, {}, d0 + 31)     # same month: never again
    check("H a month is never run twice", n2 == 0 and 0 <= n1 <= matches.AI_MONTH_CAP,
          f"{first} {n1} {n2}")
    ai_in = [i for i in dp.load_state(conn)["instruments"].values()
             if i.get("kind") == matches.MATCH_OFFER and i.get("to_cid") == pid
             and i.get("from_cid") not in (pid,)]
    gaps = sorted(int(i["sent_day"]) for i in ai_in
                  if (i.get("payload") or {}).get("ask") and i["from_cid"] != r2)
    check("H AI -> player proposals keep their 90-day gap",
          all(b - a >= matches.AI_PLAYER_GAP_DAYS for a, b in zip(gaps, gaps[1:])), str(gaps))


def main():
    print("=== marriage arrange probe ===")
    db = kuzu.Database(world_paths.db_file())
    conn = kuzu.Connection(db)
    try:
        run(conn)
    finally:
        del conn
        db.close()
    print(f"\n=== {PASS} passed, {FAIL} failed ===")
    sys.exit(0 if FAIL == 0 else 1)


if __name__ == "__main__":
    main()
