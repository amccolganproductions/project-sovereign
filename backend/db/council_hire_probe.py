"""
council_hire_probe.py - HIRE AND FIRE THE COUNCIL (Realm Statecraft 2.5,
W2-H).

  A. CANDIDATES: the adults living at his court; never a minor, a prisoner
     still held, or a foreign ruler; the seat's skill only when the lord
     knows it (else 'untried', no number); known high to low, then the
     untried; a sitting councillor listed with `swap`.
  B. APPOINT: the soul seated with every stamp (role, council_of, KNOWS_NAME
     both ways, HAS_MET); the displaced holder dismissed with consequences;
     a SWAP trades seats with no insult.
  C. DISMISS: the role comes off (council_of with it), the statecraft deed
     with its stakes (he and his kin wronged, his crimes' beneficiaries
     resent it, the keyed rival roll), his regard of the lord -20.
  D. THE EMPTY SEAT (user, 2026-10-19; the 30-day grace is retired): the
     player's emptied seat stays empty until he fills it - the ensure pass
     never mints for him, at any date, death included; an empty spymaster's
     seat watches nothing.
  E. AN OFFICER ABROAD cannot be moved or dismissed; the book says why.
  F. THE COUNCIL MOTION dismiss_officer still works, through the same door.
  G. FIRE AND RE-HIRE the same man.
  H. THE DISPATCHER: statecraft_api's appoint_candidates / appoint / dismiss.

Run through the runner (it hands this probe a pristine world copy):
    backend\\.venv\\Scripts\\python.exe backend\\db\\run_probes.py --probe council_hire_probe
"""
import datetime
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


def _op(conn, a, b):
    row = _one(conn, "MATCH (x:Character {id: $a})-[r:OPINION_OF]->"
                     "(y:Character {id: $b}) RETURN r.score", {"a": a, "b": b})
    return int(row[0]) if row and row[0] is not None else 0


def _set_op(conn, a, b, v):
    conn.execute("MATCH (x:Character {id: $a})-[r:OPINION_OF]->"
                 "(y:Character {id: $b}) DELETE r", {"a": a, "b": b})
    conn.execute("MATCH (x:Character {id: $a}), (y:Character {id: $b}) "
                 "CREATE (x)-[:OPINION_OF {score: $s}]->(y)",
                 {"a": a, "b": b, "s": int(v)})


def _roles(conn, cid):
    row = _one(conn, "MATCH (c:Character {id: $c}) RETURN c.roles, "
                     "coalesce(c.council_of, '')", {"c": cid})
    return ([str(r) for r in (row[0] or [])], row[1]) if row else ([], "")


def _set_date(conn, d):
    conn.execute("MATCH (g:GameState) SET g.current_date = $d", {"d": d})


def main_():
    import main as m
    conn = m.conn
    from db import council_engine as ce
    from db import officer_missions as om
    from db import finance_engine as fe
    from db import finance_sweep as fsw
    from db import deeds
    from db import familiarity as fam
    from db import skills
    from db import dungeon as dg
    from db import diplomacy as dp
    from db import war_engine as we
    from db.placeholder_generator import insert_placeholder_char
    from db.roster import fort_tree_ids
    import statecraft_api as sa
    dg.ensure_schema(conn)
    skills.ensure_schema(conn)

    pid = dp.player_id(conn)
    _p, top, _k = we._player_war_title(conn)
    ce.ensure_council(conn, pid)
    # Day-0 starting council seeded by seed_player_circle (idempotent; ensures
    # any starting seat filled by ensure_council above starts known as on boot).
    fam.seed_player_circle(conn)
    st = fe._load_state(conn)
    st["missions"] = []
    st.pop("council", None)
    fe._save_state(conn, st)
    day = ce._today_ord(conn)
    today = datetime.date.fromordinal(day)
    holders = {s: om.seat_holder(conn, pid, s) for s in ce.SEATS}
    fort = ce._ruler_seat(conn, pid)
    check("0. substrate: the lord, his seal, his seat and six officers",
          bool(pid and top and fort) and "captain" in holders and all(holders.values()),
          f"{pid} {top} {fort} {holders}")
    if not (pid and top and fort and all(holders.values())):
        return
    room = sorted(fort_tree_ids(conn, fort))[0]
    faith = _one(conn, "MATCH (c:Character {id: $p})-[:FOLLOWS_RELIGION]->"
                       "(r:ReligionNode) RETURN r.id", {"p": pid})
    rid = faith[0] if faith else None

    def mint(tag, age, gender="Male"):
        cid = f"ch_hire{tag}"
        dob = today.replace(year=today.year - age, day=1)
        insert_placeholder_char(conn, cid, f"Probe {tag.capitalize()}", dob,
                                gender, roles=["Resident"], religion_id=rid)
        conn.execute("MATCH (c:Character {id: $c}), (l:LocationNode {id: $l}) "
                     "CREATE (c)-[:LOCATED_IN]->(l)", {"c": cid, "l": room})
        return cid

    adult = mint("adult", 30)
    adult2 = mint("adulttwo", 34)
    minor = mint("minor", 10)
    held = mint("held", 40)
    conn.execute("MATCH (c:Character {id: $c}), (t:TitleNode {id: $t}) "
                 "CREATE (c)-[:PRISONER_OF {war_id: '', since_day: $d, "
                 "ransom: 0}]->(t)", {"c": held, "t": top, "d": day})
    # A foreign ruler visiting the court.
    g = om._graph(conn)
    mine = om._realm_top(g, top)
    foreign_top, foreign = next(((om._realm_top(g, t), h)
                                 for t, h in sorted(g["holder"].items())
                                 if h != pid and om._realm_top(g, t) != mine
                                 and g["tier"].get(t) == "Count"), ("", ""))
    if foreign:
        conn.execute("MATCH (c:Character {id: $c})-[r:LOCATED_IN]->() DELETE r",
                     {"c": foreign})
        conn.execute("MATCH (c:Character {id: $c}), (l:LocationNode {id: $l}) "
                     "CREATE (c)-[:LOCATED_IN]->(l)", {"c": foreign, "l": room})

    # ------------------------------------------------------- A. candidates
    print("\nA. candidates")
    cands = ce.appoint_candidates(conn, pid, "chancellor")
    by = {c["cid"]: c for c in cands["candidates"]}
    allc = ce.appoint_candidates(conn, pid, "chancellor", cap=10 ** 6)
    all_ids = {c["cid"] for c in allc["candidates"]}
    check("A.1 an adult at his court is a candidate", adult in all_ids,
          str(sorted(all_ids)[:10]))
    check("A.2 never a minor", minor not in all_ids)
    check("A.3 never a prisoner still held", held not in all_ids)
    check("A.4 never a foreign ruler", bool(foreign) and foreign not in all_ids,
          f"foreign={foreign}")
    check("A.5 never the lord, never the seat's own holder",
          pid not in all_ids and holders["chancellor"] not in all_ids)
    st_c = next((c for c in allc["candidates"] if c["cid"] == holders["steward"]), None)
    check("A.6 a sitting councillor is listed with swap: his seat",
          st_c is not None and st_c["swap"] == "steward", str(st_c))
    a = next((c for c in allc["candidates"] if c["cid"] == adult), {})
    check("A.7 a stranger's skill is untried: no number",
          a.get("known") is False and a.get("value") is None
          and a.get("word") == "untried", str(a))
    check("A.8 a day-0 starting councillor's skill is known: value and word",
          st_c is not None and st_c["known"] and isinstance(st_c["value"], int)
          and st_c["word"] == skills.skill_word("diplomacy", st_c["value"]),
          str(st_c))
    skills.learn_skill(conn, pid, adult, "diplomacy", "seen", 0)
    allc = ce.appoint_candidates(conn, pid, "chancellor", cap=10 ** 6)
    a = next((c for c in allc["candidates"] if c["cid"] == adult), {})
    check("A.9 a skill seen at work is shown", a.get("known") is True
          and a.get("value") == skills.skill_of(conn, adult, "diplomacy"), str(a))
    seq = [(c["known"], c["value"]) for c in allc["candidates"]]
    knowns = [v for k, v in seq if k]
    first_untried = next((i for i, (k, _v) in enumerate(seq) if not k), len(seq))
    check("A.10 known high to low, then the untried",
          knowns == sorted(knowns, reverse=True)
          and all(not k for k, _v in seq[first_untried:]), str(seq[:12]))
    check("A.11 the list is capped; the rest are counted",
          len(cands["candidates"]) <= ce.CANDIDATES_MAX
          and cands["more"] == max(0, len(allc["candidates"]) - ce.CANDIDATES_MAX))

    # The chaplain swapping into the marshal's seat would make the marshal
    # chaplain: refused when the faith ordains only the other sex.
    mg = _one(conn, "MATCH (c:Character {id: $c}) RETURN c.gender",
              {"c": holders["marshal"]})[0]
    other_sex = "Female" if mg == "Male" else "Male"
    orig = ce._chaplain_faith
    ce._chaplain_faith = lambda c, r: (orig(c, r)[0], other_sex)
    try:
        mc = ce.appoint_candidates(conn, pid, "marshal", cap=10 ** 6)["candidates"]
    finally:
        ce._chaplain_faith = orig
    chp = next((c for c in mc if c["swap"] == "chaplain"), None)
    check("A.12 a swap that would ordain the wrong sex says why",
          chp is not None and "chaplain" in chp["why_not"], str(chp))

    # --------------------------------------------------------- B. appoint
    print("\nB. appoint")
    old_chan = holders["chancellor"]
    _set_op(conn, old_chan, pid, 10)
    r = ce.appoint(conn, pid, "chancellor", adult)
    roles, council_of = _roles(conn, adult)
    met = _one(conn, "MATCH (a:Character {id: $a})-[:HAS_MET]-(b:Character {id: $b}) "
                     "RETURN 1", {"a": pid, "b": adult})
    kn = _one(conn, "MATCH (a:Character {id: $a})-[:KNOWS_NAME]->(b:Character {id: $b}) "
                    "RETURN 1", {"a": pid, "b": adult})
    kn2 = _one(conn, "MATCH (a:Character {id: $a})-[:KNOWS_NAME]->(b:Character {id: $b}) "
                     "RETURN 1", {"a": adult, "b": pid})
    check("B.1 appoint seats him with every stamp",
          r.get("ok") and "Chancellor" in roles and council_of == pid
          and bool(met) and bool(kn) and bool(kn2)
          and om.seat_holder(conn, pid, "chancellor") == adult,
          f"{r} {roles} {council_of} {met} {kn} {kn2}")
    og = _one(conn, "MATCH (c:Character {id: $a})-[:INVOLVED_IN]->(d:Deed) "
                    "WHERE d.kind = 'office_granted' RETURN d.id", {"a": adult})
    check("B.1b appoint mints an office_granted deed for the officer",
          bool(og), str(og))
    check("B.1c newly hired stranger starts at Acquaintance (tier 1, not Inner Circle) "
          "and does NOT expose unlearned skills",
          not fam.given(conn, pid, adult)
          and fam.tier(conn, pid, adult) == 1
          and fam.tiers_for(conn, pid, [adult]).get(adult) == 1
          and skills.knows_skill(conn, pid, adult, "diplomacy")
          and not skills.knows_skill(conn, pid, adult, "martial")
          and not skills.knows_skill(conn, pid, adult, "stewardship"),
          f"tier={fam.tier(conn, pid, adult)} given={fam.given(conn, pid, adult)}")
    fam.seed_player_circle(conn)
    check("B.1d reloading (seed_player_circle) does NOT retroactively promote an in-play hire",
          fam.tier(conn, pid, adult) == 1
          and not skills.knows_skill(conn, pid, adult, "martial"),
          f"tier={fam.tier(conn, pid, adult)}")
    oroles, ocouncil = _roles(conn, old_chan)
    check("B.2 the displaced chancellor is put out with consequences",
          "Chancellor" not in oroles and _op(conn, old_chan, pid) == -10
          and bool(_one(conn, "MATCH (d:Deed {id: $d}) RETURN d.kind",
                        {"d": ce.dismissal_deed_id(old_chan, "chancellor", day)})),
          f"{oroles} {_op(conn, old_chan, pid)}")
    stw, mar = holders["steward"], holders["marshal"]
    o_s, o_m = _op(conn, stw, pid), _op(conn, mar, pid)
    r = ce.appoint(conn, pid, "marshal", stw)
    check("B.3 a swap trades seats",
          r.get("ok") and r.get("swap") == "steward"
          and om.seat_holder(conn, pid, "marshal") == stw
          and om.seat_holder(conn, pid, "steward") == mar, str(r))
    check("B.4 ...and insults neither",
          _op(conn, stw, pid) == o_s and _op(conn, mar, pid) == o_m
          and not _one(conn, "MATCH (d:Deed {id: $d}) RETURN d.id",
                       {"d": ce.dismissal_deed_id(stw, "steward", day)}))
    r = ce.appoint(conn, pid, "marshal", minor)
    check("B.5 a minor cannot be appointed", not r.get("ok"), str(r))
    r = ce.appoint(conn, pid, "marshal", held)
    check("B.6 a held prisoner cannot be appointed", not r.get("ok"), str(r))

    # --------------------------------------------------------- C. dismiss
    print("\nC. dismiss")
    holders = {s: om.seat_holder(conn, pid, s) for s in ce.SEATS}
    victim = holders["marshal"]          # the old steward, now marshal
    _set_op(conn, victim, pid, 5)
    # His kin (a wife at court) and a beneficiary of a crime of his.
    wife = mint("wife", 30, "Female")
    conn.execute("MATCH (a:Character {id: $a}), (b:Character {id: $b}) "
                 "CREATE (a)-[:MARRIED_TO]->(b)", {"a": victim, "b": wife})
    friend = adult2
    crime = deeds.record(conn, "theft", victim, victim_id=pid, crime_key="theft",
                         beneficiary_ids=[friend], deed_id="deed_probe_hire_skim",
                         origin="play", text="a skim of the rolls")
    _set_op(conn, wife, pid, 0)
    _set_op(conn, friend, pid, 0)
    r = sa.do_act(conn, sa.ActBody(action="dismiss", seat="marshal"))
    roles, council_of = _roles(conn, victim)
    check("C.1 dismiss removes the role (and council_of)",
          r.get("ok") and not any(x.lower() == "marshal" for x in roles)
          and council_of == "" and om.seat_holder(conn, pid, "marshal") == "",
          f"{r} {roles} {council_of}")
    check("C.2 his regard of the lord -20", _op(conn, victim, pid) == -15,
          str(_op(conn, victim, pid)))
    did = r.get("deed_id")
    d = deeds.get(conn, did) if did else None
    check("C.3 a statecraft deed, no crime key, the lord its doer",
          d is not None and d["kind"] == "officer_dismissed"
          and not d.get("crime_key") and d.get("victim_id") == victim
          and deeds.KINDS["officer_dismissed"][0] == "statecraft", str(d))
    if d:
        sv = deeds.stake_of(conn, victim, d)
        sw = deeds.stake_of(conn, wife, d)
        sf = deeds.stake_of(conn, friend, d)
        check("C.4 the stakes: he, his wife, his crime's beneficiary wronged",
              sv[1] < 0 and sw[0] == "spouse" and sw[1] < 0
              and sf[0] == "supporter" and sf[1] < 0, f"{sv} {sw} {sf}")
        check("C.5 the wronged are told and think the worse of the lord",
              deeds.via_of(conn, wife, did) == "letter"
              and deeds.via_of(conn, friend, did) == "letter"
              and _op(conn, wife, pid) < 0 and _op(conn, friend, pid) < 0,
              f"{_op(conn, wife, pid)} {_op(conn, friend, pid)}")
    from db import temperament
    from db.religion import h01
    venge = temperament.values_of(conn, victim).get("vengefulness") or 0
    want = h01(f"dismiss_rival|{victim}|{pid}|marshal|{day}") < ce.rival_p(venge)
    edge = bool(_one(conn, "MATCH (a:Character {id: $a})-[:IS_RIVAL]-"
                           "(b:Character {id: $b}) RETURN 1", {"a": victim, "b": pid}))
    check("C.6 the rival roll is keyed by his vengefulness",
          bool(r.get("rival")) == want and (edge or not want)
          and ce.rival_p(100) > ce.rival_p(0) > ce.rival_p(-100) == 0.0,
          f"rival={r.get('rival')} want={want} edge={edge}")
    _ = crime

    # ------------------------------------------------------- D. the grace
    print("\nD. the grace")
    book = om.council_book(conn, pid)
    ms = next(s for s in book["seats"] if s["seat"] == "marshal")
    check("D.1 the book: the seat empty, no grace clock (it waits for the lord), its duty lapsed",
          ms["holder"] is None and ms["grace_days"] == 0
          and ms["on_duty"] is False, str({k: ms[k] for k in ("grace_days", "on_duty")}))
    ce.ensure_council(conn, pid)
    check("D.2 the ensure pass leaves it empty", om.seat_holder(conn, pid, "marshal") == "")
    _set_date(conn, today + datetime.timedelta(days=29))
    ce.ensure_council(conn, pid)
    check("D.3 ...on day 29 still", om.seat_holder(conn, pid, "marshal") == "")
    # The spymaster's seat emptied: nobody watches the court.
    r = ce.dismiss_officer(conn, pid, "spymaster")
    check("D.4 an empty spymaster's seat watches nothing",
          r.get("ok") and not dg._spymaster_at_home(conn, pid))
    _set_date(conn, today + datetime.timedelta(days=31))
    ce.ensure_council(conn, pid)
    check("D.5 day 31: the player's seat is STILL empty (no refill behind his back)",
          om.seat_holder(conn, pid, "marshal") == "", "")
    check("D.6 ...and so is the spymaster's",
          om.seat_holder(conn, pid, "spymaster") == "")
    chap = om.seat_holder(conn, pid, "chaplain")
    conn.execute("MATCH (c:Character {id: $c}) SET c.is_dead = true", {"c": chap})
    ce.ensure_council(conn, pid)
    check("D.7 a seat emptied by death stays empty for the player too",
          bool(chap) and om.seat_holder(conn, pid, "chaplain") == "",
          f"{chap} -> {om.seat_holder(conn, pid, 'chaplain')}")
    _set_date(conn, today)
    r = ce.appoint(conn, pid, "spymaster", adult2)
    st = fe._load_state(conn)
    check("D.8 an appointment ends the grace",
          r.get("ok") and ce.grace_days_left(st, pid, "spymaster", day) == 0
          and om.seat_holder(conn, pid, "spymaster") == adult2, str(r))
    # Untried stranger appointed to council: starts tier 1 and shows 'untried'
    # in council_book until work (standing duty / mission) teaches his seat skill.
    book_u = om.council_book(conn, pid)
    sp_u = next(s for s in book_u["seats"] if s["seat"] == "spymaster")
    check("D.8b newly hired untried spymaster starts tier 1 and shows 'untried' in council_book",
          fam.tier(conn, pid, adult2) == 1
          and not skills.knows_skill(conn, pid, adult2, "intrigue")
          and sp_u["skill"] == {"name": "intrigue", "value": None, "word": "untried"},
          f"tier={fam.tier(conn, pid, adult2)} skill={sp_u['skill']}")
    fam.seed_player_circle(conn)
    book_r = om.council_book(conn, pid)
    sp_r = next(s for s in book_r["seats"] if s["seat"] == "spymaster")
    check("D.8c seed_player_circle on reload leaves the untried hire at tier 1 / untried",
          fam.tier(conn, pid, adult2) == 1
          and sp_r["skill"] == {"name": "intrigue", "value": None, "word": "untried"},
          f"tier={fam.tier(conn, pid, adult2)} skill={sp_r['skill']}")
    om._duties(conn, st, day, pid)
    book_d = om.council_book(conn, pid)
    sp_d = next(s for s in book_d["seats"] if s["seat"] == "spymaster")
    want_iv = skills.skill_of(conn, adult2, "intrigue")
    check("D.8d a month on standing duty teaches the seat skill (other skills stay foggy, tier stays 1)",
          skills.knows_skill(conn, pid, adult2, "intrigue")
          and not skills.knows_skill(conn, pid, adult2, "diplomacy")
          and fam.tier(conn, pid, adult2) == 1
          and sp_d["skill"] == {"name": "intrigue", "value": want_iv,
                                "word": skills.skill_word("intrigue", want_iv)},
          f"tier={fam.tier(conn, pid, adult2)} skill={sp_d['skill']}")

    # --------------------------------------------------- E. abroad
    print("\nE. an officer abroad")
    stw = om.seat_holder(conn, pid, "steward")
    st = fe._load_state(conn)
    st.setdefault("missions", []).append({
        "id": "ms_probe_hire", "kind": "embassy", "officer_cid": stw,
        "owner_pid": pid, "target_tid": top, "state": "running",
        "start_day": day, "arrive_day": day + 5, "due_day": day + 20,
        "home_day": day + 25})
    fe._save_state(conn, st)
    r1 = ce.dismiss_officer(conn, pid, "steward")
    r2 = ce.appoint(conn, pid, "steward", adult2 if adult2 != stw else adult)
    r3 = ce.appoint(conn, pid, "chancellor", stw)
    book = om.council_book(conn, pid)
    ss = next(s for s in book["seats"] if s["seat"] == "steward")
    check("E.1 he cannot be dismissed while away",
          not r1.get("ok") and r1.get("reason") == ce.AWAY_WHY, str(r1))
    check("E.2 nor his seat filled over him", not r2.get("ok"), str(r2))
    check("E.3 nor he moved to another seat", not r3.get("ok"), str(r3))
    check("E.4 the book says why", ss["move_why"] == ce.AWAY_WHY, str(ss["move_why"]))
    st = fe._load_state(conn)
    st["missions"] = [x for x in st["missions"] if x["id"] != "ms_probe_hire"]
    fe._save_state(conn, st)

    # A man held at a foreign court may be put out of his seat, but keeps
    # council_of (his ransom finds the realm he serves through it).
    chan = om.seat_holder(conn, pid, "chancellor")
    conn.execute("MATCH (c:Character {id: $c}), (t:TitleNode {id: $t}) "
                 "CREATE (c)-[:PRISONER_OF {war_id: '', since_day: $d, "
                 "ransom: 0}]->(t)", {"c": chan, "t": foreign_top or top, "d": day})
    r = ce.dismiss_officer(conn, pid, "chancellor")
    roles, council_of = _roles(conn, chan)
    check("E.5 a held officer may be dismissed; he keeps council_of for his ransom",
          r.get("ok") and om.seat_holder(conn, pid, "chancellor") == ""
          and council_of == pid, f"{r} {council_of}")
    conn.execute("MATCH (c:Character {id: $c})-[r:PRISONER_OF]->() DELETE r",
                 {"c": chan})

    # ------------------------------------------------ F. the council motion
    print("\nF. the council motion")
    stw = om.seat_holder(conn, pid, "steward")
    o = _op(conn, stw, pid)
    st = fe._load_state(conn)
    st.setdefault("steward", {})[top] = {"cid": stw, "stw": 10}
    fe._save_state(conn, st)
    res = fsw.apply_decision(conn, fe, pid, top,
                             {"kind": "dismiss_officer",
                              "args": {"office": "steward"}}, by="decree")
    st = fe._load_state(conn)
    check("F.1 the motion dismiss_officer still puts him out",
          res.get("ok") and res.get("dismissed") == stw
          and om.seat_holder(conn, pid, "steward") == ""
          and _op(conn, stw, pid) == max(-100, o - 20)
          and top not in (st.get("steward") or {}), str(res))
    check("F.2 ...through the same door (the deed; the seat waits, no clock)",
          bool(res.get("deed_id"))
          and ce.grace_days_left(st, pid, "steward", day) == 0
          and om.seat_holder(conn, pid, "steward") == "")
    res = fsw.apply_decision(conn, fe, pid, top,
                             {"kind": "dismiss_officer",
                              "args": {"office": "steward"}}, by="decree")
    check("F.3 a motion on an empty seat answers no_officer",
          not res.get("ok") and res.get("reason") == "no_officer", str(res))

    # --------------------------------------------- G. fire and re-hire
    print("\nG. fire and re-hire")
    ids = {c["cid"] for c in ce.appoint_candidates(conn, pid, "steward",
                                                   cap=10 ** 6)["candidates"]}
    check("G.1 the dismissed man is a candidate again", stw in ids)
    r = ce.appoint(conn, pid, "steward", stw)
    check("G.2 ...and may be sworn again",
          r.get("ok") and om.seat_holder(conn, pid, "steward") == stw, str(r))

    # ------------------------------------------------ H. the dispatcher
    print("\nH. the dispatcher")
    r = sa.do_act(conn, sa.ActBody(action="appoint_candidates", seat="chaplain"))
    check("H.1 appoint_candidates answers a list", r.get("ok")
          and isinstance(r.get("candidates"), list) and r.get("skill") == "learning",
          str({k: r.get(k) for k in ("ok", "skill", "more")}))
    r = sa.do_act(conn, sa.ActBody(action="appoint", seat="chancellor", cid=minor))
    check("H.2 appoint refuses a minor with a reason",
          not r.get("ok") and r.get("reason"), str(r))
    r = sa.do_act(conn, sa.ActBody(action="dismiss", seat="steward"))
    r2 = sa.do_act(conn, sa.ActBody(action="dismiss", seat="steward"))
    check("H.3 dismiss twice: the second finds no one",
          r.get("ok") and not r2.get("ok") and r2.get("reason") == "no one sits there",
          f"{r} {r2}")

    # ------------------------------------------------ I. the captain seat (K5c)
    print("\nI. the captain seat")
    from db import captain as _cap
    cap0 = om.seat_holder(conn, pid, "captain")
    cap0_r0, _ = _roles(conn, cap0)
    # Stage cap0 in the castle-minted Household captain shape (on post-P4a
    # unplayed worlds generate_court mints the ruler's initial captain without
    # 'Household', whereas I.1 proves stamp_legacy_council_of's K5c Household
    # exception against an ordinary Household guard).
    conn.execute(
        "MATCH (c:Character {id: $c}) SET c.roles = $r, c.home_id = $h, c.council_of = ''",
        {"c": cap0, "r": _cap._promote_to_captain_roles(cap0_r0), "h": fort},
    )
    guard_cid = mint("guard", 28)
    conn.execute(
        "MATCH (c:Character {id: $c}) SET c.roles = $r, c.home_id = $h, c.council_of = ''",
        {"c": guard_cid, "r": ["Resident", "Household", "Guard"], "h": fort},
    )
    ce.stamp_legacy_council_of(conn)
    cap0_roles, cap0_co = _roles(conn, cap0)
    _g0_roles, g0_co = _roles(conn, guard_cid)
    check("I.1 a castle-minted captain gets council_of from the doctor (ordinary Household guard does not)",
          bool(cap0) and "Household" in cap0_roles and "Captain of the Guard" in cap0_roles
          and cap0_co == pid and g0_co == "",
          f"cap0={cap0} roles={cap0_roles} co={cap0_co} guard_co={g0_co}")

    courtier_cid = mint("courtier", 31)
    conn.execute(
        "MATCH (c:Character {id: $c}) SET c.roles = $r, c.home_id = $h, c.council_of = ''",
        {"c": courtier_cid, "r": ["Resident", "Household", "Courtier"], "h": fort},
    )
    cap_cands = ce.appoint_candidates(conn, pid, "captain", cap=10 ** 6)["candidates"]
    cap_cand_ids = {c["cid"] for c in cap_cands}
    r_courtier = ce.appoint(conn, pid, "captain", courtier_cid)
    check("I.2 a courtier cannot be appointed captain through the seat",
          courtier_cid not in cap_cand_ids and guard_cid in cap_cand_ids
          and not r_courtier.get("ok"),
          f"in_cands={courtier_cid in cap_cand_ids} r={r_courtier}")

    r_app = ce.appoint(conn, pid, "captain", guard_cid)
    g_roles, g_co = _roles(conn, guard_cid)
    prev_roles, prev_co = _roles(conn, cap0)
    check("I.3 appointing a guard through the council seat promotes him and stamps council_of (and returns previous captain to Guard)",
          r_app.get("ok")
          and "Captain of the Guard" in g_roles and "Guard" not in g_roles
          and g_co == pid
          and om.seat_holder(conn, pid, "captain") == guard_cid
          and "Guard" in prev_roles and "Captain of the Guard" not in prev_roles
          and prev_co == "",
          f"r={r_app} g=({g_roles}, {g_co}) prev=({prev_roles}, {prev_co})")

    r_dis = ce.dismiss_officer(conn, pid, "captain")
    g_roles_after, g_co_after = _roles(conn, guard_cid)
    check("I.4 dismissing through the seat returns him to the guard and clears council_of",
          r_dis.get("ok")
          and "Guard" in g_roles_after and "Captain of the Guard" not in g_roles_after
          and g_co_after == ""
          and om.seat_holder(conn, pid, "captain") == "",
          f"r={r_dis} g=({g_roles_after}, {g_co_after})")

    g_unk = mint("guardunk", 29)
    conn.execute(
        "MATCH (c:Character {id: $c}) SET c.name = 'Aaron Untried', c.roles = $r, c.home_id = $h, c.council_of = '', c.martial = 18",
        {"c": g_unk, "r": ["Resident", "Household", "Guard"], "h": fort},
    )
    g_knw = mint("guardknw", 27)
    conn.execute(
        "MATCH (c:Character {id: $c}) SET c.name = 'Zed Known', c.roles = $r, c.home_id = $h, c.council_of = '', c.martial = 10",
        {"c": g_knw, "r": ["Resident", "Household", "Guard"], "h": fort},
    )
    skills.learn_skill(conn, pid, g_knw, "martial", "seen", 0)
    cc_no_m = ce.appoint_candidates(conn, pid, "captain", cap=10 ** 6)["candidates"]
    cc_no_m_by = {c["cid"]: c for c in cc_no_m}
    first_untried_cap = next((i for i, c in enumerate(cc_no_m) if not c["known"]), len(cc_no_m))
    untried_cap_names = [(c["name"], c["cid"]) for c in cc_no_m[first_untried_cap:]]
    check("I.5a captain appoint_candidates without a Marshal shows only what the lord knows, marks unknown as untried, and sorts known before untried (untried by name)",
          cc_no_m_by.get(g_unk, {}).get("known") is False
          and cc_no_m_by.get(g_unk, {}).get("word") == "untried"
          and cc_no_m_by.get(g_unk, {}).get("band") == ""
          and cc_no_m_by.get(g_knw, {}).get("known") is True
          and cc_no_m_by.get(g_knw, {}).get("word") == skills.skill_word("martial", 10)
          and cc_no_m_by.get(g_knw, {}).get("band") == "seasoned"
          and all(not c["known"] for c in cc_no_m[first_untried_cap:])
          and untried_cap_names == sorted(untried_cap_names),
          f"unk={cc_no_m_by.get(g_unk)} knw={cc_no_m_by.get(g_knw)}")

    m_hk = mint("marshalhk", 33)
    conn.execute(
        "MATCH (c:Character {id: $c}) SET c.roles = $r, c.home_id = $h, c.council_of = '', c.martial = 14",
        {"c": m_hk, "r": ["Resident", "Household", "Household Knight"], "h": fort},
    )
    ce.appoint(conn, pid, "marshal", m_hk)
    cc_with_m = ce.appoint_candidates(conn, pid, "captain", cap=10 ** 6)["candidates"]
    cc_with_m_by = {c["cid"]: c for c in cc_with_m}
    idx_unk_m = next((i for i, c in enumerate(cc_with_m) if c["cid"] == g_unk), -1)
    idx_knw_m = next((i for i, c in enumerate(cc_with_m) if c["cid"] == g_knw), -1)
    check("I.5b captain appoint_candidates with a seated Marshal uses skills.marshal_judgement and sorts by the shown band",
          cc_with_m_by.get(g_unk, {}).get("known") is True
          and cc_with_m_by.get(g_unk, {}).get("band") == "master"
          and cc_with_m_by.get(g_unk, {}).get("word") == skills.skill_word("martial", 18)
          and 0 <= idx_unk_m < idx_knw_m,
          f"unk={cc_with_m_by.get(g_unk)} knw={cc_with_m_by.get(g_knw)} idx=({idx_unk_m}, {idx_knw_m})")

    r_two = ce.appoint(conn, pid, "captain", m_hk)
    m_hk_roles, m_hk_co = _roles(conn, m_hk)
    check("I.6 appointing a seated councillor (Marshal) as Captain strips his other council seat so he never holds two seats",
          r_two.get("ok")
          and om.seat_holder(conn, pid, "captain") == m_hk
          and om.seat_holder(conn, pid, "marshal") == ""
          and "Captain of the Guard" in m_hk_roles
          and "Household Knight" in m_hk_roles
          and "Marshal" not in m_hk_roles
          and m_hk_co == pid,
          f"r={r_two} roles={m_hk_roles} co={m_hk_co} marshal={om.seat_holder(conn, pid, 'marshal')}")


if __name__ == "__main__":
    try:
        main_()
    except Exception:
        import traceback
        traceback.print_exc()
        FAILED.append("crashed")
    print(f"\n{len(PASSED)} passed, {len(FAILED)} failed")
    if FAILED:
        print("FAILED: " + ", ".join(FAILED))
    sys.exit(1 if FAILED else 0)
