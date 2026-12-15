"""
dungeon_probe.py - THE DUNGEON (Realm Statecraft 2.4, W2-E; Argon D1-D11).

  A. CAPTURE: a captive of the lord lands LOCATED_IN his keep STRUCTURE and
     in a lock-up room (pick_cell); capture is idempotent; the castle pass
     keeps him there (room_overrides) and the gaoler's dawn round does not
     let a PRISONER_OF man out.
  B. HOUSE ARREST: a free guest chamber; confined to the castle (the one
     send_to gate turns him back, off the map included); back to the cell.
  C. THE FATES' GATES: faith (sacrifice), capacity (concubine), the minor
     fence, kin, the player never executed; every fate a statecraft deed
     with a signed stake (release glad, execution wronged + fear).
  D. RANSOM BY COURIER, both ways, and its races: a second click refused; a
     later fate voids it; a death voids it; the AI captor's letter to a held
     lord answered by his chips.
  E. ESCAPE: keyed, replay-safe odds; the npc_escape road home (or an
     immediate re-home); the alarm and its tiding; the search found only
     inside the captor's county (the same words outside); found -> a cell
     and an escape_attempt deed.
  F. DEATH clears the edge and the state (D1).
  G. THE COUNCIL: the prisoner_fate spec queues, names him, and settles;
     a settlement on a man no longer held refuses.
  H. THE OLD /api/war/act NAMES still work; GET /api/dungeon answers.

Run through the runner (it hands this probe a pristine world copy):
    backend\\.venv\\Scripts\\python.exe backend\\db\\run_probes.py --probe dungeon_probe
"""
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

PASSED, FAILED = [], []


def check(name, cond, detail=""):
    (PASSED if cond else FAILED).append(name)
    print(("PASS " if cond else "FAIL ") + name
          + (f" - {detail}" if detail and not cond else ""), flush=True)


def _rows(conn, q, p=None):
    res = conn.execute(q, p or {})
    out = []
    while res.has_next():
        out.append(res.get_next())
    return out


def _one(conn, q, p=None):
    r = _rows(conn, q, p)
    return r[0] if r else None


def _blob(b):
    try:
        return json.loads(b) if isinstance(b, str) and b else (b or {})
    except ValueError:
        return {}


def _role_of(conn, room):
    row = _one(conn, "MATCH (r:LocationNode {id: $r}) RETURN r.blob", {"r": room})
    return _blob(row[0] if row else "").get("room_role") if row else None


def _loc(conn, cid):
    row = _one(conn, "MATCH (c:Character {id: $c})-[:LOCATED_IN]->(l:LocationNode) "
                     "RETURN l.id ORDER BY l.id", {"c": cid})
    return row[0] if row else None


def _gold_t(conn, t):
    return int(_one(conn, "MATCH (t:TitleNode {id: $t}) RETURN coalesce(t.gold, 0)",
                    {"t": t})[0])


def _materialise_keep(conn, fort):
    import world_api
    s = world_api.world_settlement(fort)
    blds = (s.get("layout") or {}).get("buildings") or []
    idx = next((i for i, b in enumerate(blds) if b.get("name") == "Keep"), None)
    if idx is None:
        return None
    return world_api.world_settlement_lot(fort, idx)["structure_id"]


def main_():
    import main as m
    conn = m.conn
    from db import dungeon as dg
    from db import diplomacy as dp
    from db import deeds
    from db import death_engine as de
    from db import war_engine as we
    import player_api
    dg.ensure_schema(conn)
    pid = dg.player_id(conn)
    seat_tid, _county = player_api.primary_seat(conn, pid)
    fort = we._county_fort(conn, seat_tid) if seat_tid else None
    keep = _materialise_keep(conn, fort) if fort else None
    check("0. substrate: the lord's seat and its keep", bool(pid and seat_tid and keep),
          f"{pid} {seat_tid} {fort} {keep}")
    if not keep:
        return
    # HARNESS: a round hall-and-tower keep is built WITHOUT a gaol or cells
    # (arch_hall_tower waives them), and the dungeon then has no lock-up room
    # to answer (crime_actions.pick_cell is None by design). This probe asks
    # what the dungeon does with a lock-up, so a keep that has none is given
    # one on the world copy: its undercroft (the lowest room) is stamped the
    # gaol, exactly the blob role a built gaol carries.
    from db import crime_actions as _ca
    if not _ca._lockup_rooms(conn, fort):
        _under = _rows(
            conn, "MATCH (f:LocationNode {id: $f})-[:CONTAINS]->"
                  "(s:LocationNode)-[:CONTAINS]->(r:LocationNode) "
                  "WHERE r.type = 'Room' RETURN r.id, r.blob, r.z_level, "
                  "r.name ORDER BY r.z_level, r.id", {"f": fort})
        _under = [x for x in _under if _blob(x[1]).get("room_role")
                  == "undercroft"]
        if _under:
            _b = _blob(_under[0][1])
            _b["room_role"] = "gaol"
            conn.execute("MATCH (r:LocationNode {id: $r}) SET r.blob = $b",
                         {"r": _under[0][0], "b": json.dumps(_b)})
    day = dg.today_ord(conn)
    my_realm = dg._realm_top(conn, seat_tid)
    kin_of_player = dg._kin_ids(conn, pid)
    souls = [r for r in _rows(
        conn, "MATCH (c:Character) WHERE NOT coalesce(c.is_dead, false) "
              "AND NOT 'Player' IN c.roles AND c.dob IS NOT NULL "
              "RETURN c.id, c.gender, coalesce(c.is_noble, false) ORDER BY c.id")]
    titled = {r[0] for r in _rows(conn, "MATCH (c:Character)-[:HOLDS_TITLE]->(:TitleNode) "
                                        "RETURN DISTINCT c.id")}

    def pick(pred, n=1, avoid=()):
        out = []
        for cid, g, nob in souls:
            if cid in avoid or cid in kin_of_player or dg.edge_of(conn, cid):
                continue
            if pred(cid, g, nob):
                out.append(cid)
                if len(out) >= n:
                    break
        return out

    adult = lambda c: (dg._age(conn, c) or 0) >= 18      # noqa: E731
    used = set()
    nobles = pick(lambda c, g, nob: nob and c not in titled and adult(c), 3)
    used |= set(nobles)
    pgender = _one(conn, "MATCH (c:Character {id: $c}) RETURN c.gender", {"c": pid})[0]
    other_sex = pick(lambda c, g, nob: g and g != pgender and c not in titled
                     and adult(c), 2, avoid=used)
    used |= set(other_sex)
    minors = pick(lambda c, g, nob: (dg._age(conn, c) or 99) < 14, 1, avoid=used)
    used |= set(minors)
    foreign = pick(lambda c, g, nob: c in titled and dg._realm_top(
        conn, dg._titles_of(conn, c)[0]) != my_realm, 3, avoid=used)
    used |= set(foreign)
    print(f"  cast: nobles {nobles}, other sex {other_sex}, minor {minors}, "
          f"foreign rulers {foreign}")
    if len(nobles) < 3 or len(foreign) < 2:
        check("cast (skipped: too few souls)", True)
        return
    live = getattr(m, "character_locations", None)

    # ------------------------------------------------------------- A. capture
    print("\nA. capture -> the cell")
    a = nobles[0]
    ok = dg.capture(conn, a, seat_tid, day, "war")
    rec = dg.load_state(conn)["p"].get(a) or {}
    check("A.1 the edge is written through the one door", ok and dg.held(conn, a))
    check("A.2 anchored LOCATED_IN the keep STRUCTURE (the roster reads it)",
          _loc(conn, a) == keep, f"{_loc(conn, a)} vs {keep}")
    check("A.3 placed in a lock-up room (the dungeon by default)",
          rec.get("place") == "cell" and _role_of(conn, rec.get("room")) in ("gaol", "cell"),
          str(rec))
    check("A.4 the live map has him in that room",
          live is None or live.get(a) == rec.get("room"), str(live.get(a) if live else None))
    check("A.5 a second capture is refused (idempotent)",
          dg.capture(conn, a, seat_tid, day, "war") is False)
    check("A.6 his home and his liege are snapshot", "home" in rec and "liege" in rec)
    b = nobles[1]
    dg.capture(conn, b, seat_tid, day, "war")
    rb = dg.load_state(conn)["p"].get(b) or {}
    cells = [r for r, _n, role in __import__("db.crime_actions", fromlist=["x"])
             ._lockup_rooms(conn, fort) if role == "cell"]
    if len(cells) >= 2:
        check("A.7 a second noble gets a cell of his own",
              rb.get("room") and rb.get("room") != rec.get("room"),
              f"{rb.get('room')} vs {rec.get('room')}")
    ov = dg.room_overrides(conn, fort)
    check("A.8 the castle pass override holds him in his room",
          ov.get(a) == rec.get("room") and ov.get(b) == rb.get("room"))
    import tick_engine
    locs = {a: rec.get("room")}
    now_abs = (day + 3) * 1440 + 10 * 60
    try:
        tick_engine._GAOL_ROUND_DAY.pop(fort, None)
        import datetime as _dt
        tick_engine._gaoler_round(fort, 10, _dt.date.fromordinal(day + 3).isoformat(),
                                  locs, {}, now_abs)
    except Exception as exc:
        print(f"  gaoler round raised: {exc}")
    check("A.9 the gaoler's dawn round does not let a PRISONER_OF man out",
          locs.get(a) == rec.get("room"), str(locs))
    # a settle pass (the boot reload) with him off the live map: the castle
    # puts him INTO his locked cell, never at a post, never out loose
    import random as _rnd
    L0 = {}
    try:
        tick_engine._castle_pass(fort, 10, _dt.date.fromordinal(day).isoformat(),
                                 L0, set(), [], _rnd.Random(1))
    except Exception as exc:
        print(f"  castle pass raised: {exc}")
    check("A.10 a settle pass stands him in his cell (no post, no seal)",
          L0.get(a) == rec.get("room"), f"{L0.get(a)} vs {rec.get('room')}")

    # ------------------------------------------------------- B. house arrest
    print("\nB. house arrest")
    r = dg.apply_fate(conn, pid, a, "house_arrest")
    ra = dg.load_state(conn)["p"].get(a) or {}
    if r.get("ok"):
        check("B.1 a free guest chamber, and he sleeps there",
              ra.get("place") == "house" and _role_of(conn, ra.get("room")) == "guest_chamber"
              and dg._bed_of(conn, a) == ra.get("room"), str(ra))
        check("B.2 confined to the castle", dg.confined(a, conn))
        from db import idle_engine as ie
        L = {a: ra.get("room")}
        how = ie.send_to(conn, fort, a, "x", None, "", L, now_abs, why="probe")
        check("B.3 the gate turns him back (off the map is refused)", how == "held", how)
        out_struct = _one(conn, "MATCH (s:LocationNode) WHERE s.type = 'Structure' "
                                "RETURN s.id ORDER BY s.id")[0]
        check("B.4 a room outside the castle is refused; one inside is not",
              dg.refuse_room(conn, a, "x", out_struct + "_other")
              and not dg.refuse_room(conn, a, ra.get("room"), keep))
        r2 = dg.apply_fate(conn, pid, a, "house_arrest")
        check("B.5 clicked twice: the second says why", not r2.get("ok")
              and "already" in (r2.get("reason") or ""), str(r2))
        r3 = dg.apply_fate(conn, pid, a, "cell")
        ra = dg.load_state(conn)["p"].get(a) or {}
        check("B.6 back to the cells", r3.get("ok") and ra.get("place") == "cell", str(r3))
    else:
        check("B.1 (no free guest chamber: the chip says why)",
              "guest chamber" in (r.get("reason") or ""), str(r))

    # ----------------------------------------------------------- C. gates
    print("\nC. the fates' gates")
    from db import religion
    old_faith = dg._faith(conn, pid)
    religion.follow(conn, pid, "rel_catholic")
    opts = {o["fate"]: o for o in dg.fate_options(conn, pid, a)}
    check("C.1 sacrifice needs the captor's faith tenet",
          not opts["sacrifice"]["available"] and "gods" in opts["sacrifice"]["why_not"])
    if other_sex:
        os_ = other_sex[0]
        dg.capture(conn, os_, seat_tid, day, "war")
        o2 = {o["fate"]: o for o in dg.fate_options(conn, pid, os_)}
        check("C.2 a faith with no concubines: the concubine fate says so",
              not o2["concubine"]["available"]
              and "concubines" in o2["concubine"]["why_not"], o2["concubine"]["why_not"])
        religion.follow(conn, pid, "rel_norse")
        o3 = {o["fate"]: o for o in dg.fate_options(conn, pid, os_)}
        check("C.3 the old gods: sacrifice and a concubine are open",
              o3["sacrifice"]["available"] and o3["concubine"]["available"],
              f"{o3['sacrifice']} {o3['concubine']}")
        # capacity: fill the house
        from db import religion_mechanics as rm
        cap = rm.marriage_capacity(conn, pid)
        fill = pick(lambda c, g, nob: True, max(0, cap["concubines_max"] - cap["concubines"]),
                    avoid=used | {os_})
        for f in fill:
            conn.execute("MATCH (k:Character {id: $k}), (p:Character {id: $p}) "
                         "CREATE (k)-[:CONCUBINE_OF {since: date('1066-01-01')}]->(p)",
                         {"k": f, "p": pid})
        o4 = {o["fate"]: o for o in dg.fate_options(conn, pid, os_)}
        check("C.4 a full house: no room under marriage_capacity",
              not o4["concubine"]["available"] and "full" in o4["concubine"]["why_not"],
              o4["concubine"]["why_not"])
        for f in fill:
            conn.execute("MATCH (k:Character {id: $k})-[r:CONCUBINE_OF]->"
                         "(p:Character {id: $p}) DELETE r", {"k": f, "p": pid})
        # the concubine herself: bonds severed, a chamber, the verdict
        sp = dg._spouses(conn, os_)
        r = dg.apply_fate(conn, pid, os_, "concubine")
        check("C.5 taken as concubine: CONCUBINE_OF, out of the cells, a verdict",
              r.get("ok") and bool(_one(conn, "MATCH (k:Character {id: $k})-[:CONCUBINE_OF]->"
                                              "(p:Character {id: $p}) RETURN p.id",
                                        {"k": os_, "p": pid}))
              and not dg.held(conn, os_) and r.get("verdict") in
              ("content", "resigned", "resentful") and "voice" not in r, str(r))
        if sp:
            check("C.6 her marriage is broken (FORMER_SPOUSE_OF)",
                  not dg._spouses(conn, os_) and bool(_one(
                      conn, "MATCH (a:Character {id: $a})-[:FORMER_SPOUSE_OF]->"
                            "(b:Character {id: $b}) RETURN b.id", {"a": os_, "b": sp[0]})))
        conn.execute("MATCH (k:Character {id: $k})-[r:CONCUBINE_OF]->(:Character) DELETE r",
                     {"k": os_})
    if minors:
        mn = minors[0]
        dg.capture(conn, mn, seat_tid, day, "war")
        o5 = {o["fate"]: o for o in dg.fate_options(conn, pid, mn)}
        check("C.7 the minor fence: no execution, torture, sacrifice or concubine",
              all(not o5[f]["available"] and "child" in o5[f]["why_not"]
                  for f in ("execute", "torture", "sacrifice", "concubine")))
        dg.release(conn, mn, "probe", day)
    kin = sorted(k for k in kin_of_player if dg._alive(conn, k)
                 and not dg.edge_of(conn, k) and (dg._age(conn, k) or 0) >= 18)
    kin = [k for k in kin if _one(conn, "MATCH (c:Character {id: $c}) RETURN c.gender",
                                  {"c": k})[0] != pgender and dg._close_kin(conn, pid, k)]
    if kin:
        dg.capture(conn, kin[0], seat_tid, day, "war")
        o6 = {o["fate"]: o for o in dg.fate_options(conn, pid, kin[0])}
        check("C.8 never his own blood as a concubine",
              not o6["concubine"]["available"] and "blood" in o6["concubine"]["why_not"],
              o6["concubine"]["why_not"])
        dg.release(conn, kin[0], "probe", day)
    else:
        print("  SKIP C.8: no adult close kin of the other sex")
    religion.follow(conn, pid, old_faith or "rel_catholic")
    # the player as a prisoner is never executed
    foe_top = dg._realm_top(conn, dg._titles_of(conn, foreign[2] if len(foreign) > 2
                                                  else foreign[1])[0])
    foe_ruler = dg.ruler_of_title(conn, foe_top)
    dg.capture(conn, pid, foe_top, day, "war")
    o7 = {o["fate"]: o for o in dg.fate_options(conn, foe_ruler, pid)}
    check("C.9 the lord held: never executed, sacrificed, tortured or made a concubine",
          all(not o7[f]["available"] for f in ("execute", "sacrifice", "torture",
                                                "concubine"))
          and o7["ransom"]["available"], str({k: v["why_not"] for k, v in o7.items()}))
    # D: the AI captor's letter to the held lord, answered by his chips
    r = dg.apply_fate(conn, foe_ruler, pid, "ransom", by="ai")
    inst_id = r.get("inst_id")
    st_d = dp.load_state(conn)
    arrive = int((st_d["instruments"].get(inst_id) or {}).get("arrive_day") or day)
    dp.daily_step(conn, arrive)
    pend = [p for p in dp.pending_for(conn, pid) if p["inst_id"] == inst_id]
    check("D.1 the captor's ransom letter reaches the held lord, with chips",
          r.get("ok") and pend and {a_["id"] for a_ in pend[0]["answers"]} == {"pay", "refuse"},
          str(r) + str(pend)[:200])
    conn.execute("MATCH (c:Character {id: $c}) SET c.gold = 10000000", {"c": pid})
    ans = dp.answer(conn, inst_id, "pay", arrive)
    check("D.2 'Pay the ransom' pays the DEMANDED price and frees him",
          ans.get("ok") and not dg.edge_of(conn, pid), str(ans))

    # the fates' deeds
    c_rel = nobles[1]
    r = dg.apply_fate(conn, pid, c_rel, "release")
    did = dg._deed_id("prisoner_released", c_rel, day)
    dd = deeds.get(conn, did)
    st_k = deeds.stake_of(conn, c_rel, dd, None) if dd else ("", 0)
    check("C.10 release: freed, a statecraft deed, the prisoner glad of it",
          r.get("ok") and not dg.held(conn, c_rel) and dd and dd.get("crime_key") == ""
          and st_k[1] > 0, f"{r} {st_k}")
    victim = nobles[2]
    dg.capture(conn, victim, seat_tid, day, "war")
    vkin = sorted(k for k in dg._kin_ids(conn, victim) if dg._alive(conn, k) and k != pid)
    fear0 = dg._score(conn, vkin[0], pid, "FEAR_OF") if vkin else 0
    r = dg.apply_fate(conn, pid, victim, "execute")
    dd = deeds.get(conn, dg._deed_id("prisoner_executed", victim, day))
    check("C.11 execution: dead, the edge gone (D1), a cruel statecraft deed",
          r.get("ok") and not dg.edge_of(conn, victim) and dd is not None
          and victim not in dg.load_state(conn)["p"], str(r))
    if vkin and dd:
        kst = deeds.stake_of(conn, vkin[0], dd, None)
        check("C.12 his kin are wronged, and fear the lord more",
              kst[1] < 0 and dg._score(conn, vkin[0], pid, "FEAR_OF") > fear0,
              f"{kst} fear {fear0}->{dg._score(conn, vkin[0], pid, 'FEAR_OF')}")

    # the remaining fates run, each to a clean answer (accepted or refused)
    print("\nC2. conversion, price, banish, recruit, torture")
    my_faith = dg._faith(conn, pid)
    infidel = pick(lambda c, g, nob: adult(c) and c not in titled
                   and dg._faith(conn, c) and dg._faith(conn, c) != my_faith, 1,
                   avoid=used)
    if infidel:
        cv = infidel[0]
        used.add(cv)
        dg.capture(conn, cv, seat_tid, day, "war")
        r = dg.apply_fate(conn, pid, cv, "conversion")
        if r.get("ok") and r.get("accepted"):
            check("C.13 conversion accepted: he follows the lord's faith",
                  dg._faith(conn, cv) == my_faith, str(r))
        else:
            r2 = dg.apply_fate(conn, pid, cv, "conversion")
            check("C.13 conversion refused: the refusal stands 90 days",
                  r.get("ok") and not r2.get("ok") and "refus" in (r2.get("reason") or ""),
                  f"{r} / {r2}")
        dg.release(conn, cv, "probe", day)
    else:
        print("  SKIP C.13: no soul of another faith")
    pr = None
    for cid_ in sorted(titled):
        if cid_ in used or cid_ in kin_of_player or dg.edge_of(conn, cid_) \
                or not dg._alive(conn, cid_) or cid_ == pid:
            continue
        dg.capture(conn, cid_, seat_tid, day, "war")
        opts_ = dg._price_options(conn, pid, cid_, dg.rec_of(conn, cid_))
        if opts_:
            pr = (cid_, opts_[0]["arg"])
            break
        dg.release(conn, cid_, "probe", day)
    if not pr:
        # no captive in this world has a price: give one a claim on the
        # lord's own county, which he may renounce for his freedom
        cl = pick(lambda c, g, nob: adult(c) and c not in titled, 1, avoid=used)
        if cl:
            dg.capture(conn, cl[0], seat_tid, day, "war")
            conn.execute("MATCH (c:Character {id: $c}), (t:TitleNode {id: $t}) "
                         "CREATE (c)-[:CLAIM_ON {kind: 'probe', since_day: $d, "
                         "expires_day: $e}]->(t)",
                         {"c": cl[0], "t": seat_tid, "d": day, "e": day + 3650})
            opts_ = dg._price_options(conn, pid, cl[0], dg.rec_of(conn, cl[0]))
            pr = (cl[0], opts_[0]["arg"]) if opts_ else None
    if pr:
        used.add(pr[0])
        r = dg.apply_fate(conn, pid, pr[0], "price", pr[1])
        check("C.14 a price asked: paid (and freed) or refused, never a crash",
              r.get("ok") and (r.get("accepted") is False or not dg.held(conn, pr[0])),
              str(r))
        if dg.held(conn, pr[0]):
            r2 = dg.apply_fate(conn, pid, pr[0], "price", pr[1])
            check("C.15 a refused price waits before it is asked again",
                  not r2.get("ok"), str(r2))
            dg.release(conn, pr[0], "probe", day)
    else:
        print("  SKIP C.14: no titled captive with a price to pay")
    bn = pick(lambda c, g, nob: adult(c) and c not in titled, 1, avoid=used)
    if bn:
        bn = bn[0]
        used.add(bn)
        dg.capture(conn, bn, seat_tid, day, "war")
        conn.execute("MATCH (c:Character {id: $c}) SET c.gold = 500", {"c": bn})
        g0 = _gold_t(conn, seat_tid)
        r = dg.apply_fate(conn, pid, bn, "banish")
        where = _one(conn, "MATCH (c:Character {id: $c})-[:LOCATED_IN]->(l:LocationNode) "
                           "RETURN l.type ORDER BY l.id", {"c": bn})
        check("C.16 banished: freed, his purse to your chest, in a town, barred",
              r.get("ok") and not dg.held(conn, bn) and _gold_t(conn, seat_tid) >= g0 + 500
              and dg.is_banished(conn, bn, pid)
              and (where is None or where[0] == "Settlement"), f"{r} {where}")
    rc = pick(lambda c, g, nob: adult(c) and c not in titled, 1, avoid=used)
    if rc:
        rc = rc[0]
        used.add(rc)
        dg.capture(conn, rc, seat_tid, day, "war")
        dg._bump(conn, rc, pid, "OPINION_OF", 80)
        r = dg.apply_fate(conn, pid, rc, "recruit")
        roles = _one(conn, "MATCH (c:Character {id: $c}) RETURN c.roles", {"c": rc})[0] or []
        check("C.17 recruit: a place at court taken (Resident) or declined",
              r.get("ok") and ((r.get("accepted") and "Resident" in roles
                                and not dg.held(conn, rc))
                               or r.get("accepted") is False), str(r))
        if dg.held(conn, rc):
            dg.release(conn, rc, "probe", day)
    tt = pick(lambda c, g, nob: adult(c) and c not in titled, 1, avoid=used)
    if tt:
        tt = tt[0]
        used.add(tt)
        dg.capture(conn, tt, seat_tid, day, "war")
        conn.execute("MATCH (c:Character {id: $c}) SET c.health = 90", {"c": tt})
        r = dg.apply_fate(conn, pid, tt, "torture")
        h, raw = _one(conn, "MATCH (c:Character {id: $c}) RETURN c.health, "
                            "c.temp_traits", {"c": tt})
        check("C.18 torture: one sober line, health lost, Wounded",
              r.get("ok") and len(r.get("lines") or []) == 1 and int(h) < 90
              and "Wounded" in str(raw or ""), f"{r} {h} {str(raw)[:120]}")
        r2 = dg.apply_fate(conn, pid, tt, "torture")
        check("C.19 not again before he mends", not r2.get("ok"), str(r2))
        dg.release(conn, tt, "probe", day)
    # no death mid-sentence
    pm = pick(lambda c, g, nob: adult(c) and c not in titled, 1, avoid=used)
    if pm:
        pm = pm[0]
        used.add(pm)
        dg.capture(conn, pm, seat_tid, day, "war")
        m.active_parley_members.add(pm)
        try:
            r = dg.apply_fate(conn, pid, pm, "execute")
        finally:
            m.active_parley_members.discard(pm)
        check("C.20 no execution while he is in talk with the lord",
              not r.get("ok") and dg.held(conn, pm) and dg._alive(conn, pm), str(r))
        dg.release(conn, pm, "probe", day)

    # ---------------------------------------------------- D. ransom by courier
    print("\nD. ransom by courier")
    x = foreign[0]
    dg.capture(conn, x, seat_tid, day, "war")
    payer, payer_top = dg._ransom_payer(conn, x)
    r = dg.apply_fate(conn, pid, x, "ransom")
    check("D.3 the demand rides as an instrument (no gold moves yet)",
          r.get("ok") and r.get("sent") and dg.held(conn, x), str(r))
    r2 = dg.apply_fate(conn, pid, x, "ransom")
    check("D.4 clicked twice: a ransom is already asked",
          not r2.get("ok") and "already" in (r2.get("reason") or ""), str(r2))
    # the race: a later fate voids it
    r3 = dg.apply_fate(conn, pid, x, "torture")
    inst = dp.load_state(conn)["instruments"].get(r["inst_id"]) or {}
    check("D.5 any other fate voids the ransom in flight",
          r3.get("ok") and inst.get("state") == "void", f"{r3} {inst.get('state')}")
    # a fresh demand, and the man dies before the letter arrives
    st_x = dg.load_state(conn)
    st_x["p"][x]["ransom"] = ""
    dg.save_state(conn, st_x)
    r = dg.apply_fate(conn, pid, x, "ransom")
    de.kill(conn, x, "illness")
    inst = dp.load_state(conn)["instruments"].get(r.get("inst_id") or "") or {}
    check("D.6 a death voids his ransom and drops his state (D1)",
          inst.get("state") == "void" and not dg.edge_of(conn, x)
          and x not in dg.load_state(conn)["p"], str(inst.get("state")))
    # an AI payer answers on arrival
    y = foreign[1]
    dg.capture(conn, y, seat_tid, day, "war")
    payer, payer_top = dg._ransom_payer(conn, y)
    if payer_top:
        conn.execute("MATCH (t:TitleNode {id: $t}) SET t.gold = 99999999",
                     {"t": payer_top})
    g0 = _gold_t(conn, seat_tid)
    r = dg.apply_fate(conn, pid, y, "ransom")
    arrive = int(r.get("arrive_day") or day)
    # the courier spine's cursor is monotonic: step to the first day it has
    # not yet crossed (an instrument due earlier arrives on it)
    dp.daily_step(conn, max(arrive, int(dp.load_state(conn)["cursor"]) + 1))
    inst = dp.load_state(conn)["instruments"].get(r.get("inst_id") or "") or {}
    replies = [i for i in dp.load_state(conn)["instruments"].values()
               if i.get("reply_of") == r.get("inst_id")]
    outcome = (replies[0].get("payload") or {}).get("outcome") if replies else None
    check("D.7 on arrival his people answer, and a reply rides back",
          r.get("ok") and outcome in ("paid", "refused", "poor"), f"{r} {outcome}")
    if outcome == "paid":
        check("D.8 paid: counted coin to the captor's title, and he goes home",
              not dg.held(conn, y) and _gold_t(conn, seat_tid) > g0)
    else:
        print(f"  D.8 not reached: the keyed answer was {outcome}")
        dg.release(conn, y, "probe", day)

    # ----------------------------------------------------------- E. escape
    print("\nE. escape")
    e1 = nobles[0]                      # still in his cell from A
    rec = dg.load_state(conn)["p"].get(e1) or {}
    mk = dg._month_key(day)
    p1 = dg.escape_odds(conn, e1, rec, mk)
    p2 = dg.escape_odds(conn, e1, rec, mk)
    check("E.1 the escape odds are keyed and replay-safe",
          p1 == p2 and 0 < p1[0] <= 0.5 and p1[1] in ("bribe", "lock", "help", "slip"), str(p1))
    check("E.2 the monthly die is keyed on the man and the month",
          dg.h01(f"escape|{e1}|{mk}") == dg.h01(f"escape|{e1}|{mk}"))
    eid = dg.escape(conn, e1, day, p1[1], p1[2])
    est = dg.load_state(conn)["esc"].get(eid) or {}
    js = [j for j in tick_engine._load_journeys() if j.get("trip_id") == est.get("trip")]
    check("E.3 he is gone: the edge, and either an npc_escape road home or an "
          "immediate re-home",
          eid and not dg.edge_of(conn, e1) and (
              (js and js[0].get("kind") == "npc_escape")
              or (not est.get("trip") and _loc(conn, e1) == est.get("home"))),
          f"{est} journeys {len(js)}")
    check("E.4 the fugitive's road is not a public train",
          not js or js[0].get("public") is False)
    dg.daily_step(conn, day + 1)
    v = dg.view(conn)
    esc_v = next((e for e in v["escapes"] if e["esc_id"] == eid), None)
    check("E.5 the alarm at the gaoler's next round: a tiding and a Search chip",
          esc_v and esc_v["alarmed"] and esc_v["search"]["available"]
          and any(t["esc_id"] == eid for t in v["tidings"]), str(esc_v))
    # the search can find him only inside the captor's county
    from db import rider_fog
    cap_county = rider_fog._county_of_place(conn, fort)
    real_county, real_odds = dg._escapee_county, dg.search_odds
    try:
        dg.search_odds = lambda *a_, **k_: 1.0
        dg._escapee_county = lambda *a_, **k_: "elsewhere"
        rs = dg.search(conn, eid, day + 1)
        check("E.6 beyond the county: 'no trace of him', even on a sure search",
              rs.get("ok") and rs.get("found") is False
              and "no trace" in " ".join(rs.get("lines") or []), str(rs))
        rs2 = dg.search(conn, eid, day + 1)
        check("E.7 one search per escape", not rs2.get("ok"), str(rs2))
        # a second escape, still inside the county
        dg.capture(conn, e1, seat_tid, day + 2, "war")
        eid2 = dg.escape(conn, e1, day + 2, "lock", "")
        dg.daily_step(conn, day + 3)
        dg._escapee_county = lambda *a_, **k_: cap_county
        rs3 = dg.search(conn, eid2, day + 3)
        rec3 = dg.load_state(conn)["p"].get(e1) or {}
        dd = deeds.get(conn, dg._deed_id("escape_attempt", e1, day + 2))
        check("E.8 inside the county the search finds him: back to a CELL, a deed",
              rs3.get("found") is True and dg.held(conn, e1)
              and rec3.get("place") == "cell" and dd is not None, f"{rs3} {rec3}")
    finally:
        dg.search_odds, dg._escapee_county = real_odds, real_county
    # the road home lands
    if js:
        dg.on_escape_home(conn, js[0])
        check("E.9 the escapee's road ends at home",
              _loc(conn, e1) is not None and (dg.load_state(conn)["esc"].get(eid) or {})
              .get("done"))

    # ------------------------------------------------------------ F. death
    print("\nF. death")
    f1 = pick(lambda c, g, nob: adult(c) and c not in titled, 1, avoid=used)
    if f1:
        dg.capture(conn, f1[0], seat_tid, day, "war")
        de.kill(conn, f1[0], "illness")
        check("F.1 death deletes PRISONER_OF and the dungeon state",
              not dg.edge_of(conn, f1[0]) and f1[0] not in dg.load_state(conn)["p"])
        used.add(f1[0])

    # ---------------------------------------------------------- G. council
    print("\nG. the council")
    g1 = pick(lambda c, g, nob: adult(c) and c not in titled, 1, avoid=used)
    if g1:
        g1 = g1[0]
        used.add(g1)
        dg.capture(conn, g1, seat_tid, day, "war")
        q = dg.queue_council(conn, pid, g1, "release")
        from db import finance_engine as fe
        from db import finance_matters as fmat
        from db import finance_sweep as fsw
        line = fmat.proposal_line(q.get("proposal"), {})
        check("G.1 'Put it to the council' queues the structured spec, named",
              q.get("ok") and q["proposal"]["kind"] == "prisoner_fate"
              and set(q["proposal"]["args"]) >= {"cid", "fate", "arg"}
              and dg._name(conn, g1) in line, f"{q} / {line}")
        res = fsw.apply_decision(conn, fe, pid, seat_tid,
                                 {"kind": "prisoner_fate", "args": q["proposal"]["args"]},
                                 by="carried")
        check("G.2 carried: it settles through the dungeon's door",
              res.get("ok") and not dg.held(conn, g1), str(res))
        res2 = fsw.apply_decision(conn, fe, pid, seat_tid,
                                  {"kind": "prisoner_fate", "args": q["proposal"]["args"]},
                                  by="carried")
        check("G.3 a settlement on a man no longer held refuses",
              not res2.get("ok") and "not held" in (res2.get("reason") or ""), str(res2))

    # ------------------------------------------------- H. the old HTTP names
    print("\nH. /api/war/act and /api/dungeon")
    import war_api
    import dungeon_api
    h1 = pick(lambda c, g, nob: adult(c) and c not in titled, 1, avoid=used)
    if h1:
        h1 = h1[0]
        dg.capture(conn, h1, seat_tid, day, "war")
        v = dungeon_api.dungeon_view()
        card = next((p for p in v.get("prisoners") or [] if p["cid"] == h1), None)
        check("H.1 GET /api/dungeon: his card, every fate with available/why_not",
              card and len(card["fates"]) == len(dg.FATES)
              and all("available" in f and "why_not" in f for f in card["fates"]),
              str(v)[:300])
        r = war_api.war_act(war_api.WarActBody(action="ransom_demand", cid=h1))
        check("H.2 /api/war/act ransom_demand still answers (a letter now)",
              r.get("ok") or "kin" in (r.get("reason") or ""), str(r))
        r = war_api.war_act(war_api.WarActBody(action="set_free", cid=h1))
        check("H.3 /api/war/act set_free still frees", r.get("ok") and not dg.held(conn, h1),
              str(r))
        r = war_api.war_act(war_api.WarActBody(action="pay_own_ransom"))
        check("H.4 /api/war/act pay_own_ransom still answers", "ok" in r, str(r))
        rr = dungeon_api.dungeon_act(dungeon_api.DungeonActBody(cid=h1, fate="execute"))
        check("H.5 POST /api/dungeon/act on a freed man says why",
              not rr.get("ok") and rr.get("reason"), str(rr))

    # ------------------------------ K. a realm's seat is a castle; the price
    print("\nK. a duke's or king's seat is a Fortification; the price names its title")
    from db import manpower, titles
    realm_ts = _rows(conn, "MATCH (t:TitleNode) WHERE t.tier IN ['Duke', 'King'] "
                           "RETURN t.id, t.tier ORDER BY t.id")
    polygon, fortified, wrong = [], [], []
    for tid_, _tier in realm_ts:
        f_ = we._county_fort(conn, tid_)
        trow_ = _one(conn, "MATCH (l:LocationNode {id: $l}) RETURN l.type",
                     {"l": f_}) if f_ else None
        ty = trow_[0] if trow_ else None
        seat = manpower.realm_seat_county(conn, tid_)
        has_fort = bool(seat and _one(
            conn, "MATCH (c:LocationNode {id: $c})-[:CONTAINS]->(f:LocationNode) "
                  "WHERE f.type = 'Fortification' RETURN f.id", {"c": seat}))
        if ty in ("Duchy", "Kingdom"):
            polygon.append(tid_)
        if ty == "Fortification":
            fortified.append(tid_)
        if has_fort and ty != "Fortification":
            wrong.append(tid_)
    check("K.1 no Duke or King seat resolves to a map polygon (_county_fort)",
          realm_ts and not polygon and fortified, f"{polygon[:3]} {len(fortified)}/{len(realm_ts)}")
    check("K.2 a realm whose seat county has a fort resolves to it", not wrong, str(wrong[:3]))
    duke_t = next((t for t in fortified if _one(
        conn, "MATCH (c:Character)-[:HOLDS_TITLE]->(t:TitleNode {id: $t}) "
              "WHERE NOT 'Player' IN c.roles AND NOT coalesce(c.is_dead, false) "
              "RETURN c.id", {"t": t})), None)
    if duke_t:
        dh = _one(conn, "MATCH (c:Character)-[:HOLDS_TITLE]->(t:TitleNode {id: $t}) "
                        "RETURN c.id ORDER BY c.id", {"t": duke_t})[0]
        seat_f = we._county_fort(conn, duke_t)
        no_bed = _one(conn, "MATCH (c:Character {id: $c})-[:SLEEPS_AT]->(l:LocationNode) "
                            "RETURN l.id", {"c": dh}) is None
        home = dg._home_of(conn, dh)
        ty = _one(conn, "MATCH (l:LocationNode {id: $l}) RETURN l.type", {"l": home})
        check("K.3 a duke's home is a Fortification, never the duchy polygon",
              ty and ty[0] == "Fortification", f"{home} {ty}")
        # a prisoner of a DUKE is held in the duke's castle, not on a polygon
        cap_ = pick(lambda c, g, nob: adult(c) and c not in titled, 1, avoid=used)
        if cap_:
            used.add(cap_[0])
            dg.capture(conn, cap_[0], duke_t, day, "war")
            at = _one(conn, "MATCH (l:LocationNode {id: $l}) RETURN l.type",
                      {"l": _loc(conn, cap_[0])})
            check("K.4 a prisoner of a duke stands in the duke's fort",
                  _loc(conn, cap_[0]) == seat_f and at and at[0] == "Fortification",
                  f"{_loc(conn, cap_[0])} vs {seat_f}")
            dg.release(conn, cap_[0], "probe", day, send_home=False)
        # the fort his OWN BED stands in comes before his title's seat
        rooms = dg._rooms_by_role(conn, fort, "guest_chamber")
        if rooms and seat_f != fort:
            conn.execute("MATCH (c:Character {id: $c})-[r:SLEEPS_AT]->(:LocationNode) "
                         "DELETE r", {"c": dh})
            conn.execute("MATCH (c:Character {id: $c}), (l:LocationNode {id: $l}) "
                         "CREATE (c)-[:SLEEPS_AT]->(l)", {"c": dh, "l": rooms[0]})
            check("K.5 a lord who lives away from his seat goes home to the fort "
                  "his bed stands in", dg._home_of(conn, dh) == fort,
                  f"{dg._home_of(conn, dh)} vs bed-fort {fort} seat {seat_f}")
            conn.execute("MATCH (c:Character {id: $c})-[r:SLEEPS_AT]->(:LocationNode) "
                         "DELETE r", {"c": dh})
        else:
            print("  SKIP K.5: no free guest chamber to sleep a duke in")
    else:
        print("  SKIP K.3-5: no landed duke or king in this world")

    # the price names its title; a cession goes through titles.transfer
    from db import death_engine as de
    from db import station_meetings
    ctx_ = dg._ctx(conn)
    held_by_pid = set(dg._titles_of(conn, pid))
    cand = None
    for cid_ in sorted(titled):
        if cid_ in used or cid_ in kin_of_player or cid_ == pid or dg.edge_of(conn, cid_) \
                or not dg._alive(conn, cid_) or dg._titles_of(conn, cid_) == []:
            continue
        mine_ = dg._titles_of(conn, cid_)
        if set(mine_) & held_by_pid:
            continue
        cand = cid_
        break
    spare = next((t for t, tier_ in _rows(conn, "MATCH (t:TitleNode) WHERE t.tier = 'Count' "
                                                "RETURN t.id, t.tier ORDER BY t.id")
                  if cand and t not in held_by_pid
                  and t > max(dg._titles_of(conn, cand))   # never his own (highest)
                  and _one(conn, "MATCH (c:Character)-[:HOLDS_TITLE]->(t:TitleNode {id: $t}) "
                                 "RETURN c.id", {"t": t})), None)
    if cand and spare:
        used.add(cand)
        old_holder = _one(conn, "MATCH (c:Character)-[:HOLDS_TITLE]->(t:TitleNode {id: $t}) "
                                "RETURN c.id", {"t": spare})[0]
        titles.transfer(conn, spare, cand, "probe", day)
        gov = pick(lambda c, g, nob: adult(c) and c not in titled, 1, avoid=used)
        if gov:
            used.add(gov[0])
            conn.execute("MATCH (c:Character {id: $c}), (t:TitleNode {id: $t}) "
                         "CREATE (c)-[:GOVERNS {since_day: $d}]->(t)",
                         {"c": gov[0], "t": spare, "d": day})
        dg._ctx_reset()
        dg.capture(conn, cand, seat_tid, day, "war")
        opts_ = dg._price_options(conn, pid, cand, dg.rec_of(conn, cand))
        cede_ = next((o for o in opts_ if o["arg"] == f"cede:{spare}"), None)
        spare_name = dg._ctx(conn).title_name(spare)
        check("K.6 'Demand a price': the cession's label names the title",
              cede_ and spare_name and spare_name in cede_["label"]
              and cede_["label"].startswith("cede "), str(opts_))
        calls = []
        orig_run = station_meetings.run
        station_meetings.run = lambda c, *a, **k: (calls.append(1), orig_run(c, *a, **k))[1]
        res = None
        try:
            for d_ in range(day, day + 600, 7):
                res = dg._fate_price(conn, pid, cand, dg.rec_of(conn, cand),
                                     f"cede:{spare}", d_, "The captive")
                if res.get("accepted"):
                    break
        finally:
            station_meetings.run = orig_run
        check("K.7 a cession is accepted in the end", res and res.get("accepted"), str(res))
        if res and res.get("accepted"):
            holders = _rows(conn, "MATCH (c:Character)-[:HOLDS_TITLE]->"
                                  "(t:TitleNode {id: $t}) RETURN c.id", {"t": spare})
            check("K.8 the title passes through titles.transfer: ONE holder, the lord",
                  holders == [[pid]], str(holders))
            check("K.9 the new holder is no heir to what he holds",
                  not _rows(conn, "MATCH (c:Character {id: $c})-[:HEIR_TO]->"
                                  "(t:TitleNode {id: $t}) RETURN c.id", {"c": pid, "t": spare}))
            check("K.10 the old governor's office is cleaned up",
                  not _rows(conn, "MATCH (:Character)-[g:GOVERNS]->(t:TitleNode {id: $t}) "
                                  "RETURN g.since_day", {"t": spare}))
            tier_s = de.TIER_ORDER.get(ctx_._title.get(spare, ("",))[0], 0)
            edges = _rows(conn, "MATCH (t:TitleNode {id: $t})-[:DE_FACTO_VASSAL_OF]->"
                                "(l:TitleNode) RETURN l.id, l.tier", {"t": spare})
            now_held = set(dg._titles_of(conn, pid))
            higher_own = {t for t in now_held if t != spare and de.TIER_ORDER.get(ctx_._title.get(t, ("",))[0], 0) > tier_s}
            check("K.11 OI-2861: DE_FACTO edge points to a strictly greater tier (inside the lord's own realm when he holds one)",
                  all(l != spare and de.TIER_ORDER.get(tr or "", 0) > tier_s for l, tr in edges)
                  and (any(l in higher_own for l, _ in edges) if higher_own else all(l not in now_held for l, _ in edges)),
                  str(edges))
            check("K.12 station_meetings.run ran after the cession", len(calls) >= 1,
                  str(calls))
        else:
            dg.release(conn, cand, "probe", day)
    else:
        print("  SKIP K.6-12: no foreign lord / spare county to cede in this world")
    rc = None
    cl2 = pick(lambda c, g, nob: adult(c) and c not in titled, 1, avoid=used)
    if cl2:
        used.add(cl2[0])
        dg.capture(conn, cl2[0], seat_tid, day, "war")
        conn.execute("MATCH (c:Character {id: $c}), (t:TitleNode {id: $t}) "
                     "CREATE (c)-[:CLAIM_ON {kind: 'probe', since_day: $d, "
                     "expires_day: $e}]->(t)",
                     {"c": cl2[0], "t": seat_tid, "d": day, "e": day + 3650})
        dg._ctx_reset()
        rc = next((o for o in dg._price_options(conn, pid, cl2[0], dg.rec_of(conn, cl2[0]))
                   if o["arg"] == f"renounce:{seat_tid}"), None)
        check("K.13 'renounce the claim on <title>' names the title",
              rc and rc["label"] == f"renounce the claim on {dg._ctx(conn).title_name(seat_tid)}",
              str(rc))
        dg.release(conn, cl2[0], "probe", day)

    print(f"\n{len(PASSED)} passed, {len(FAILED)} failed")
    if FAILED:
        print("FAILED: " + ", ".join(FAILED))
        sys.exit(1)


if __name__ == "__main__":
    main_()
