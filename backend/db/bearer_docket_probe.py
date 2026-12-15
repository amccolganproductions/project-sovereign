"""
bearer_docket_probe.py - news reaches the lord by a bearer, not by his docket
(bug inbox 11-03: db/bearer.py, matters.refresh_holds, post_api.read_letter).

Runs offline on a COPY of the world (no server, no model):
    backend\\.venv\\Scripts\\python.exe backend\\db\\run_probes.py --probe bearer_docket_probe

THE LAW UNDER TEST
------------------
  A  AN OLD WORLD     a world whose bearer state is empty is only SEEDED by the
                      first sweep: nothing is held, every card is as it was
  B  A HELD KIND      a steward's matter (arrears) is invisible to the docket, its
                      summary and its count until the lord OPENS the officer's
                      letter (post_api.read_letter), then visible; the engines and
                      the council still read it (raw_docket, acute_matter)
  C  AN UN-HELD KIND  skim_found (his own eyes) is visible at once and never held
  D  A VACANT OFFICE  the marshal's ask falls back (chancellor -> steward); with no
                      one at the table at all there is NO hold and the card shows
  E  A SITTING        a sitting that hears a matter releases it (the chair's pick;
                      the moot's call is wired)
  F  A PETITION       advancement comes as the petitioner's own letter and is held
                      until it is opened; the petitioner does not also walk up;
                      appeal / khul' / concubine stay in person
  G  GOSSIP           a deed about a stranger is not carried up to the lord; one
                      about his kin, his household or himself is
  I  REVIEW FIXES     (Argon, 11-03) the pressing kinds come IN PERSON (riot, the
                      audit's finding); the digest is written in the evening and
                      takes the day's facts; a sitting / a delivered council
                      recommendation releases its card; a talk does not offer a
                      held card; household and county gossip; a grievance is not
                      double-gated; a letter away; the lord's own office; a lapsed
                      elbow ask is not news; bearer's own epoch; terminal letters
"""
import contextlib
import datetime
import io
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


def rows(conn, q, p=None):
    res = conn.execute(q, p or {})
    out = []
    while res.has_next():
        out.append(res.get_next())
    return out


def quiet(fn, *a, **kw):
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        res = fn(*a, **kw)
    return res, buf.getvalue().splitlines()


def main_():
    import main as m
    conn = m.conn
    import finance_api
    import post_api
    from db import finance_elbow as fin_elbow
    from db import bearer
    from db import council_session as cs
    from db import finance_engine as fe
    from db import finance_matters as fmat
    from db import matters
    from db import petitions
    from db import post_engine as pe
    from db import word

    pid = matters.player_id(conn)
    title = matters.lord_title(conn, pid)
    if not pid or not title:
        print("SKIP: the lord holds no title")
        return
    TID = title["id"]
    if finance_api._conn is None:
        finance_api.configure(conn)
    post_api.configure(conn, get_room=lambda cid: None)
    today = matters._today(conn)
    table = bearer._council(conn, pid)
    if not table:
        print("SKIP: the lord has no household table")
        return

    # bf1107 G-SPAN-2: a YOUNG world (within bearer.YOUNG_WORLD_DAYS of the start date) no longer
    # just seeds on its first sweep - this probe's "old world" sections need an old clock.
    import datetime as _dt
    from db.population_engine import START_DATE as _SD
    conn.execute("MATCH (g:GameState) SET g.current_date = $d",
                 {"d": _SD + _dt.timedelta(days=bearer.YOUNG_WORLD_DAYS + 120)})

    def clean_finance(**over):
        st = fe._load_state(conn)
        for k in ("audit_last", "loan_sched", "loan_missed", "loans", "geld", "arrears",
                  "unrest", "matters", "officer_goals", "proposal", "agenda",
                  "decisions", "overruled", "facts", "tax_next", "elbow_holds"):
            st.pop(k, None)
        st.update(over)
        fe._save_state(conn, st)
        matters.bump_epoch()

    def set_roles(cid, roles):
        conn.execute("MATCH (c:Character {id: $c}) SET c.roles = $r", {"c": cid, "r": roles})

    def office_holder(role):
        return next((c for c, rs in bearer._council(conn, pid) if role in rs), "")

    def ids_of(lst):
        return {x["id"] for x in lst}

    def letter_of(mid):
        h = bearer._load(conn)["holds"].get(mid) or {}
        return pe.load_letter(conn, h.get("letter") or "") if h.get("letter") else None

    def open_letter(lid):
        pe._give_item(conn, lid, pid)
        pe.set_state(conn, pe.load_letter(conn, lid), "delivered_hand")
        return post_api.read_letter(lid)

    # make sure a steward, a marshal and a chancellor sit at the table
    need = ["steward", "marshal", "chancellor"]
    for role in need:
        if not office_holder(role):
            for c, cur in bearer._council(conn, pid):
                if not any(x in cur for x in need):
                    set_roles(c, [role.capitalize()])
                    break
    STEWARD = office_holder("steward")

    # ===================================================================== A
    print("\n--- A: an old world ---")
    clean_finance(arrears={TID: 1})
    matters.save_matters_state(conn, {})
    matters.bump_epoch()
    mid = f"fiscal:{TID}:arrears"
    made, _o = quiet(matters.refresh_holds, conn, pid)
    check("A the first sweep only SEEDS an old world: nothing is held",
          made == 0 and not bearer.held_ids(conn), str(bearer.held_ids(conn)))
    check("A ...and every card shows as it always did (the arrears card is on the docket)",
          mid in ids_of(matters.docket(conn, pid)))

    # ===================================================================== B
    print("\n--- B: a held kind ---")
    clean_finance()
    matters.save_matters_state(conn, {})
    quiet(matters.refresh_holds, conn, pid)           # seeds an empty world
    base_count = matters.summary(conn, pid)["count"]
    clean_finance(arrears={TID: 1})
    made, lines = quiet(matters.refresh_holds, conn, pid)
    check("B a new steward matter is held on the officer's digest letter",
          made >= 1 and mid in bearer.held_ids(conn), str(lines[-3:]))
    check("B ...invisible to the docket view", mid not in ids_of(matters.docket(conn, pid)))
    check("B ...and to its summary count (the lord's number does not move)",
          matters.summary(conn, pid)["count"] == base_count
          and mid not in [m_["id"] for m_ in matters.cached_docket(conn, pid)],
          f"{matters.summary(conn, pid)['count']} vs {base_count}")
    check("B ...while the engines and the table read it (raw_docket)",
          mid in ids_of(matters.raw_docket(conn, pid)))
    acute = fmat.acute_matter(conn, fe._load_state(conn), title,
                              cs.fiscal_blobs(conn, TID), today)
    check("B ...the council's fiscal matter is not gated", bool(acute), str(acute))
    lt = letter_of(mid)
    check("B the letter is the steward's own, to the lord, and sealed",
          lt is not None and lt["sender_cid"] == STEWARD and lt["recipient_cid"] == pid
          and lt.get("state") == "queued", str(lt and (lt.get("sender_cid"), lt.get("state"))))
    view = open_letter(lt["id"]) if lt else {}
    check("B the lord opens it (post_api.read_letter) - the card joins the docket",
          mid in ids_of(matters.docket(conn, pid)) and mid not in bearer.held_ids(conn),
          str(view)[:160])
    check("B ...and the summary counts it", matters.summary(conn, pid)["count"] == base_count + 1,
          f"{matters.summary(conn, pid)['count']} vs {base_count}")
    made2, _o = quiet(matters.refresh_holds, conn, pid)
    check("B ...it is not held again by the next sweep (it is not news twice)",
          made2 == 0 and mid not in bearer.held_ids(conn))

    # a letter read by another road (answering a paper) also releases
    clean_finance()
    quiet(matters.refresh_holds, conn, pid)
    st = fe._load_state(conn)
    st["officer_goals"] = {TID: {"steward": {"kind": "set_policy", "args": {"table": "lean"}}}}
    fe._save_state(conn, st)
    matters.bump_epoch()
    sid = f"fiscal:{TID}:steward_ask"
    quiet(matters.refresh_holds, conn, pid)
    lt2 = letter_of(sid)
    check("B a steward's ask is held too", sid in bearer.held_ids(conn) and lt2 is not None)
    if lt2:
        pe.set_state(conn, lt2, "read")
        matters.bump_epoch()
        quiet(matters.refresh_holds, conn, pid)
        check("B ...a letter found read by any road releases its card on the next sweep",
              sid not in bearer.held_ids(conn) and sid in ids_of(matters.docket(conn, pid)))

    # ===================================================================== C
    print("\n--- C: the audit's finding comes in person ---")
    clean_finance(audit_last={TID: {"found": True, "total_pence": 500, "day": today}})
    matters.save_matters_state(conn, {})
    quiet(matters.refresh_holds, conn, pid)            # seeds
    clean_finance(audit_last={TID: {"found": True, "total_pence": 500, "day": today + 0}})
    skim = f"fiscal:{TID}:skim_found"
    chancellor = office_holder("chancellor")
    # a fresh finding: re-run the first sweep as a fresh minting
    st_b = bearer._load(conn)
    st_b["seen"].pop(skim, None)
    bearer._save(conn, st_b)
    quiet(matters.refresh_holds, conn, pid)
    h_sk = bearer.walk_holds(conn).get(skim)
    check("C skim_found waits for the chancellor's audit walk-up: held, route walk, his",
          bool(h_sk) and skim not in ids_of(matters.docket(conn, pid))
          and h_sk.get("by") == chancellor and h_sk.get("office") == "chancellor",
          str(h_sk))
    check("C ...but the table and the engines still read it (raw_docket)",
          skim in ids_of(matters.raw_docket(conn, pid)))
    # crime-flow B1/D1/FR1: the chancellor walks up with a finding no earlier than 09:00 on DAY 3 (Day 1
    # is the building, Day 2 the steward's books); this probe's `today` may be the world's first days,
    # so the ask is read at the first hour he may come (or later, on an older clock)
    from db.world_start import START_DATE as _WSD
    _ask_min = max(today * 1440 + 600, (_WSD.toordinal() + 2) * 1440 + 9 * 60)
    ask_a = fin_elbow.pending_ask(fe._load_state(conn), TID, _ask_min // 1440, now_min=_ask_min)
    check("C the audit ask is told at DELIVERY and carries the card it releases",
          bool(ask_a) and ask_a.get("latch_at_delivery")
          and ((ask_a.get("flags_extra") or {}).get("bearer_walk") or {}).get("matter_id") == skim,
          str(ask_a))
    fl_a = (ask_a or {}).get("flags_extra") or {}
    fin_elbow.on_arrival_raised(conn, dict(fl_a, steward_ask={"key": ask_a["key"]}), today * 1440 + 600)
    last_a = (fe._load_state(conn).get("audit_last") or {}).get(TID) or {}
    check("C the chancellor has told him: the card joins the docket and the finding is told",
          skim in ids_of(matters.docket(conn, pid)) and skim not in bearer.held_ids(conn)
          and last_a.get("told") is True, str(last_a))
    check("C ...and the walk-up's talk offers the card (matter_offer reads bearer_walk)",
          "bearer_walk" in open(os.path.join(os.path.dirname(os.path.abspath(__file__)),
                                             "finance_elbow.py"), encoding="utf-8").read())
    # the valve: a walk-up that never comes lets the card go after six hours
    bearer.hold(conn, skim, "walk", chancellor, "")
    b_ = bearer._load(conn)
    b_["holds"][skim].update(route="walk", until_min=today * 1440 + 100)
    bearer._save(conn, b_)
    check("C a walk hold is not released before its hour", bearer.lapse_walks(conn, today * 1440 + 50) == 0
          and skim in bearer.held_ids(conn))
    check("C ...and is released when the six hours pass (the valve)",
          bearer.lapse_walks(conn, today * 1440 + 101) == 1 and skim not in bearer.held_ids(conn))

    # ===================================================================== D
    print("\n--- D: a vacant office ---")
    clean_finance()
    quiet(matters.refresh_holds, conn, pid)
    mar_old = office_holder("marshal")
    held_roles = dict(bearer._council(conn, pid))
    if mar_old:
        set_roles(mar_old, [r.capitalize() for r in held_roles[mar_old] if r != "marshal"] or ["Resident"])
    st = fe._load_state(conn)
    st["officer_goals"] = {TID: {"marshal": {"kind": "raise_retinue", "args": {}}}}
    fe._save_state(conn, st)
    matters.bump_epoch()
    mk = f"fiscal:{TID}:marshal_ask"
    quiet(matters.refresh_holds, conn, pid)
    lt3 = letter_of(mk)
    chan, stew = office_holder("chancellor"), office_holder("steward")
    check("D a vacant marshal's matter falls back to the chancellor (else the steward)",
          lt3 is not None and lt3["sender_cid"] == (chan or stew),
          str(lt3 and lt3["sender_cid"]))
    # nobody at the table: no hold, the card shows
    clean_finance()
    quiet(matters.refresh_holds, conn, pid)
    members = [c for c, _r in bearer._council(conn, pid)]
    for c in members:
        conn.execute("MATCH (c:Character {id: $c}) SET c.council_of = ''", {"c": c})
    st = fe._load_state(conn)
    st["arrears"] = {TID: 1}
    st["officer_goals"] = {TID: {"steward": {"kind": "set_policy", "args": {"table": "lean"}}}}
    fe._save_state(conn, st)
    matters.bump_epoch()
    quiet(matters.refresh_holds, conn, pid)
    check("D with no officer at all there is NO hold: the card shows as it did",
          mid in ids_of(matters.docket(conn, pid)) and not bearer.held_ids(conn),
          str(bearer.held_ids(conn)))
    for c in members:
        conn.execute("MATCH (c:Character {id: $c}) SET c.council_of = $p", {"c": c, "p": pid})

    # ===================================================================== E
    print("\n--- E: a sitting ---")
    bearer.hold(conn, mid, "letter", STEWARD, "ltr_gone_probe")
    check("E (a held card, for the sitting to hear)", mid in bearer.held_ids(conn))
    matters._release_heard(conn, mid)
    check("E the chair presenting a matter to the table releases its hold",
          mid not in bearer.held_ids(conn))
    here = os.path.dirname(os.path.abspath(__file__))
    check("E the moot's call releases the cases it will hear (wired)",
          "bearer.release_many" in open(os.path.join(here, "moot_session.py"),
                                        encoding="utf-8").read())
    check("E post_api.read_letter releases on opening (wired)",
          "release_letter" in open(os.path.join(here, "..", "post_api.py"),
                                   encoding="utf-8").read())

    # ===================================================================== F
    print("\n--- F: a petition ---")
    from db.placeholder_generator import insert_placeholder_char
    fort = petitions._household_fort(conn, pid)
    room = (rows(conn, "MATCH (f:LocationNode {id: $f})-[:CONTAINS]->(:LocationNode)-[:CONTAINS]->"
                       "(r:LocationNode) WHERE r.type = 'Room' RETURN r.id ORDER BY r.id",
                 {"f": fort}) or [[None]])[0][0] if fort else None
    PET = "ch_probe_bearer_pet"
    insert_placeholder_char(conn, PET, "Petra Petitioner",
                            datetime.date(datetime.date.fromordinal(today).year - 30, 3, 3),
                            "Female", is_noble=False, roles=["Resident"])
    if room:
        conn.execute("MATCH (c:Character {id: $c}), (r:LocationNode {id: $r}) "
                     "CREATE (c)-[:SLEEPS_AT]->(r)", {"c": PET, "r": room})
    matters.save_matters_state(conn, {})
    quiet(matters.refresh_holds, conn, pid)
    rec = petitions.open_petition(conn, "advancement", PET, today, pid=pid, check=False)
    check("F a petition by letter is minted", rec is not None)
    if rec:
        pl = pe.load_letter(conn, rec.get("letter") or "") if rec.get("letter") else None
        check("F ...it is the petitioner's own letter to the lord",
              pl is not None and pl["sender_cid"] == PET and pl["recipient_cid"] == pid,
              str(rec.get("letter")))
        check("F ...its card is held out of the docket until he opens it",
              rec["id"] in bearer.held_ids(conn)
              and rec["id"] not in ids_of(matters.docket(conn, pid)))
        check("F ...the store still holds the petition (raw_docket)",
              rec["id"] in ids_of(matters.raw_docket(conn, pid)))
        check("F ...and the petitioner does not also walk up",
              not [p for p in petitions.open_petitions(conn)
                   if not p.get("staged") and not p.get("letter")])
        if pl:
            open_letter(pl["id"])
            check("F he opens it: the card joins the docket",
                  rec["id"] in ids_of(matters.docket(conn, pid)))
    check("F appeal, khul' permission and concubine leave are not letter petitions",
          not set(("appeal", "khul_permission", "concubine_leave"))
          & set(bearer.LETTER_PETITIONS))

    # ===================================================================== H
    print("\n--- H: the model writes the digest ---")
    clean_finance()
    matters.save_matters_state(conn, {})
    quiet(matters.refresh_holds, conn, pid)
    os.environ["SOVEREIGN_NO_LLM"] = "0"
    try:
        st = fe._load_state(conn)
        st["arrears"] = {TID: 1}
        fe._save_state(conn, st)
        matters.bump_epoch()
        quiet(matters.refresh_holds, conn, pid)
        dl = letter_of(mid)
        dr = (dl or {}).get("draft") or {}
        check("H with a model the digest is minted BLANK, held for the drafter (purpose officer_digest)",
              bool(dl) and dr.get("purpose") == "officer_digest" and not dl.get("body")
              and pe.unwritten(conn, dl), str(dr)[:200])
        check("H ...its facts are the card (line, lede, due) - data for the model, never shown",
              bool(dr.get("facts")) and "wages" in " ".join(dr["facts"]).lower(),
              str(dr.get("facts")))
        payload = word._letter_payload(conn, dl["sender_cid"], pid, dr.get("facts") or [],
                                       pe.place_of_char(conn, dl["sender_cid"]),
                                       purpose=dr["purpose"], office=dr.get("office") or "")
        check("H ...the drafter's purpose names the office that writes",
              payload.get("purpose", "").startswith(f"the {dr.get('office')}'s letter to the lord"),
              str(payload.get("purpose")))
        pe._give_item(conn, dl["id"], pid)          # in his hand, but not yet written
        blank = post_api.read_letter(dl["id"]) if dl else {}
        check("H a blank page cannot be 'opened': the card stays held",
              blank.get("refused") and mid in bearer.held_ids(conn), str(blank)[:120])
        # a second matter the same day joins the SAME unwritten digest
        st = fe._load_state(conn)
        st["unrest"] = st.get("unrest") or {}
        st["officer_goals"] = {TID: {"steward": {"kind": "set_policy", "args": {"table": "lean"}}}}
        fe._save_state(conn, st)
        matters.bump_epoch()
        quiet(matters.refresh_holds, conn, pid)
        sid2 = f"fiscal:{TID}:steward_ask"
        l2_ = letter_of(sid2)
        check("H two steward matters the same day ride ONE letter",
              bool(l2_) and bool(dl) and l2_["id"] == dl["id"]
              and len((pe.load_letter(conn, dl["id"]).get("draft") or {}).get("facts") or []) >= 2)
        pe.finish_draft(conn, pe.load_letter(conn, dl["id"]),
                        {"body": "probe words", "greeting": "", "closing": ""})
        check("H the model's words land and the letter is a letter",
              not pe.unwritten(conn, pe.load_letter(conn, dl["id"])))
    finally:
        os.environ["SOVEREIGN_NO_LLM"] = "1"

    # ===================================================================== I
    print("\n--- I: Argon's review ---")
    clean_finance()
    matters.save_matters_state(conn, {})
    quiet(matters.refresh_holds, conn, pid)            # seeds an empty world
    now0 = today * 1440 + 600

    def syn(mid, kind, **kw):
        d = {"id": mid, "kind": kind, "title_id": TID, "line": f"the {kind}", "lede": "",
             "due_day": 0, "ref": {}}
        d.update(kw)
        return d

    # 1 riot: pressing, comes in person (the steward, else the marshal)
    rid = f"fiscal:{TID}:riot:cprobe"
    made, _o = quiet(bearer.sweep, conn, pid, [syn(rid, "riot")], today, now0)
    h_r = bearer.walk_holds(conn).get(rid) or {}
    check("I1 a riot is held for its walk-up: route walk, the steward's",
          made == 1 and h_r.get("office") == "steward" and h_r.get("by") == STEWARD
          and rid in bearer.held_ids(conn), str(h_r))
    st_ = fe._load_state(conn)
    asks = list(fin_elbow._bearer_walk_asks(conn, st_, pid, now0))
    check("I1 ...and the elbow stages it as an ask carrying the card",
          len(asks) == 1 and asks[0][0]["office"] == "steward"
          and asks[0][0]["flags_extra"]["bearer_walk"]["matter_id"] == rid, str(asks)[:200])
    if asks:
        fin_elbow.on_arrival_raised(conn, dict(asks[0][0]["flags_extra"],
                                               steward_ask={"key": asks[0][0]["key"]}), now0)
        check("I1 ...delivered, the card is released and the ask is done",
              rid not in bearer.held_ids(conn)
              and asks[0][0]["key"] in (fe._load_state(conn).get("elbow_done") or {}))
    # no steward: the marshal brings it; the lord his own steward: not held
    sid2 = f"fiscal:{TID}:riot:cprobe2"
    stew_roles = bearer._council(conn, pid)
    stew_old = dict(stew_roles).get(STEWARD)
    mar_cid = office_holder("marshal")
    spare = next((c for c, rs in bearer._council(conn, pid)
                  if c != STEWARD and not any(x in rs for x in need)), "")
    if not mar_cid and spare:
        set_roles(spare, ["Marshal"])           # (section D left the table without one)
    set_roles(STEWARD, ["Resident"])
    quiet(bearer.sweep, conn, pid, [syn(sid2, "riot")], today, now0)
    h_r2 = bearer.walk_holds(conn).get(sid2) or {}
    check("I1 with no steward the marshal brings the riot",
          h_r2.get("office") == "marshal" and h_r2.get("by") == office_holder("marshal"),
          f"{h_r2} table={bearer._council(conn, pid)} lord_holds={[bearer.lord_holds(conn, pid, o) for o in ('steward', 'marshal')]}")
    set_roles(STEWARD, [r.capitalize() for r in stew_old])
    bearer.release(conn, sid2)
    if not mar_cid and spare:
        set_roles(spare, ["Resident"])

    # 3 a sitting that takes a matter releases it; a delivered recommendation too
    aid = f"fiscal:{TID}:arrears"
    clean_finance(arrears={TID: 1})
    bearer.hold(conn, aid, "letter", STEWARD, "ltr_gone_probe")
    raw = {m_["id"]: m_ for m_ in matters.raw_docket(conn, pid)}
    mot = (raw.get(aid) or {}).get("motion") or {}
    spec = {"kind": mot.get("kind"), "args": dict(mot.get("args") or {})} if mot.get("kind") else None
    if spec:
        quiet(matters.card_for, conn, spec, pid, TID)
        check("I3 a council convened on a held matter (card_for) releases its hold",
              aid not in bearer.held_ids(conn))
    else:
        check("I3 (arrears card carries a motion)", False, str(raw.get(aid)))
    from db import council_recs
    bearer.hold(conn, aid, "letter", STEWARD, "ltr_gone_probe")
    council_recs.add(conn, TID, {"key": aid, "matter_id": aid, "verdict": "carried",
                                 "motion": {"kind": "set_tax", "args": {"rate": "light"},
                                            "line": "ease the render"},
                                 "seated": [], "votes": {}})
    check("I3 an absent council's rec still unheard leaves the card held",
          aid in bearer.held_ids(conn))
    council_recs.mark_delivered(conn, TID, aid)
    check("I3 ...its word delivered, the card (with the rec on it) joins the docket",
          aid not in bearer.held_ids(conn))

    # 4 a talk does not offer a held card
    bearer.hold(conn, aid, "letter", STEWARD, "ltr_gone_probe")
    check("I4 a held card is not in the parley's matter list (outside a formal sitting)",
          aid not in ids_of(matters._member_docket(conn, pid, fresh=True)))
    check("I4 ...but a formal sitting's raw docket still has it",
          aid in ids_of(matters.raw_docket(conn, pid)))
    bearer.release(conn, aid)
    check("I4 ...released, the talk offers it again",
          aid in ids_of(matters._member_docket(conn, pid, fresh=True)))

    # 5 the household, and a deed with no county
    from db import name_knowledge
    near2 = {c for c, _r in bearer._council(conn, pid)} | {pid} | word._kin(conn, pid)
    servant = next((r[0] for r in rows(
        conn, "MATCH (c:Character) WHERE 'Household' IN c.roles "
              "AND coalesce(c.is_dead, false) = false RETURN c.id ORDER BY c.id")
        if r[0] not in near2 and name_knowledge._serves_this_lord(conn, r[0], pid)), "")
    if servant:
        check("I5 a servant of his hall (not at his table) concerns the lord",
              bearer.concerns_lord(conn, pid, {servant}))
    from db import recognition
    seat_c = sorted(recognition.seat_counties(conn, pid))
    fort_ = petitions._household_fort(conn, pid)
    if seat_c and fort_ and recognition._county_of(conn, fort_) in seat_c:
        conn.execute("CREATE (d:Deed {id: 'deed_probe_bearer', kind: 'theft', fort_id: $f})",
                     {"f": fort_})
        stranger2 = next((r[0] for r in rows(
            conn, "MATCH (c:Character) WHERE NOT coalesce(c.is_dead, false) "
                  "RETURN c.id ORDER BY c.id") if r[0] not in near2
            and not name_knowledge._serves_this_lord(conn, r[0], pid)), "")
        # bf1104c W3: the county clause is gone. A stranger's CRIME on his land is the
        # chancellor's, not his (crime_key set = a crime); a deed that is no crime keeps
        # the household clauses, and a close-circle soul's crime still counts.
        conn.execute("MATCH (d:Deed {id: 'deed_probe_bearer'}) SET d.crime_key = 'theft'")
        check("I5 a stranger's theft on his fort no longer concerns the lord (chancellor's)",
              bool(stranger2) and not bearer.concerns_lord(conn, pid, {stranger2},
                                                           "deed_probe_bearer"))
        check("I5 ...but a theft done to one of his council does",
              bool(bearer._council(conn, pid)) and bearer.concerns_lord(
                  conn, pid, {stranger2, bearer._council(conn, pid)[0][0]},
                  "deed_probe_bearer"))
        conn.execute("MATCH (d:Deed {id: 'deed_probe_bearer'}) SET d.kind = 'shame', "
                     "d.crime_key = ''")
        check("I5 a deed that is no crime still reaches him through his household",
              bool(servant) and bearer.concerns_lord(conn, pid, {servant, stranger2},
                                                     "deed_probe_bearer"))
        conn.execute("MATCH (d:Deed {id: 'deed_probe_bearer'}) DETACH DELETE d")

    # 6 a grievance is already told in person; a pressed one is a hall case
    check("I6 grievance is not a digest kind (the page brings it in person)",
          "grievance" not in bearer.DIGEST_OFFICE)
    bearer.hold(conn, "case:probe_g", "letter", STEWARD, "")
    quiet(bearer.sweep, conn, pid, [syn("case:probe_g", "hall_case")], today, now0)
    check("I6 a hold whose matter has become a hall case is let go",
          "case:probe_g" not in bearer.held_ids(conn))
    here = os.path.dirname(os.path.abspath(__file__))
    check("I6 the moot's call releases the cases it READS as well as hears",
          'det.get("read")' in open(os.path.join(here, "moot_session.py"),
                                    encoding="utf-8").read())

    # 7 a letter written in the evening goes to where he stands then
    lt7_id = bearer._letter_to_lord(conn, STEWARD, pid, "officer_digest", ["a fact."],
                                    {"office": "steward"})
    lt7 = pe.load_letter(conn, lt7_id) if lt7_id else None
    real_lp = word.lord_place
    try:
        word.lord_place = lambda *a, **k: "place_probe_away"
        moved = bearer.route_to_lord(conn, lt7, pid) if lt7 else False
        check("I7 a lord away is written to where he is (not his bed)",
              moved and pe.load_letter(conn, lt7_id)["to_place"] == "place_probe_away",
              f"{moved} {lt7 and (lt7.get('state'), lt7.get('to_place'))} seat={word.seat_of(conn, pid)} "
              f"travelling={word._lord_travelling(conn, pid)}")
    finally:
        word.lord_place = real_lp
    lt7b = pe.load_letter(conn, lt7_id) if lt7_id else None
    check("I7 ...and back at his seat the address returns to it",
          bearer.route_to_lord(conn, lt7b, pid)
          and pe.load_letter(conn, lt7_id)["to_place"] == word.seat_of(conn, pid))

    # 8 a lapsed day-one elbow ask is not news to the sweep
    mid8 = f"fiscal:{TID}:steward_ask"
    st8 = fe._load_state(conn)
    st8["elbow_holds"] = {TID: {"steward": {"sig": ["set_policy", {}], "until_min": 5,
                                            "raised": False}}}
    fe._save_state(conn, st8)
    fin_elbow._LAPSE["booted"], fin_elbow._LAPSE["next"] = True, 0
    b8 = bearer._load(conn)
    b8["seen"].pop(mid8, None)
    bearer._save(conn, b8)
    quiet(fin_elbow.sweep_holds, conn, 10 ** 7)
    check("I8 a lapsed elbow ask is marked seen (no digest re-holds it)",
          mid8 in bearer._load(conn)["seen"])

    # 9 bearer's own epoch: a hold does not rebuild matters' raw docket
    e0, b0 = matters.epoch(), bearer.epoch()
    bearer.hold(conn, "probe:epoch", "letter", STEWARD, "")
    bearer.release(conn, "probe:epoch")
    check("I9 holds bump bearer's epoch, not matters' (one docket build per pulse)",
          matters.epoch() == e0 and bearer.epoch() > b0)

    # 10 the lord holds the office himself
    clean_finance(arrears={TID: 1})
    matters.save_matters_state(conn, {})
    quiet(matters.refresh_holds, conn, pid)
    role_old = rows(conn, "MATCH (c:Character {id: $c}) RETURN c.roles", {"c": pid})[0][0]
    set_roles(pid, list(role_old) + ["Steward"])
    try:
        b10 = bearer._load(conn)
        b10["seen"].pop(mid, None)
        bearer._save(conn, b10)
        quiet(matters.refresh_holds, conn, pid)
        check("I10 a matter of an office the lord holds himself is not held",
              mid not in bearer.held_ids(conn) and bearer.lord_holds(conn, pid, "steward"))
    finally:
        set_roles(pid, list(role_old))
    # 11 held_ids is a fresh read (no cache to go stale)
    b11 = bearer._load(conn)
    b11["holds"]["probe:direct"] = {"route": "letter", "by": "", "letter": "", "day": today}
    ms11 = matters.load_matters_state(conn)
    ms11["bearer"] = b11
    matters.save_matters_state(conn, ms11)
    check("I11 held_ids sees a direct save_matters_state at once",
          "probe:direct" in bearer.held_ids(conn))
    bearer.release(conn, "probe:direct")

    # 12 any terminal letter releases; never hold on a terminal one
    for st_name in ("purloined", "lost", "replied", "ignored"):
        t12 = bearer._letter_to_lord(conn, STEWARD, pid, "officer_digest", ["f."],
                                     {"office": "steward"})
        bearer.hold(conn, "probe:t12", "letter", STEWARD, t12)
        pe.set_state(conn, pe.load_letter(conn, t12), st_name)
        quiet(bearer.sweep, conn, pid, [syn("probe:t12", "arrears")], today, now0)
        check(f"I12 a {st_name} letter releases its card", "probe:t12" not in bearer.held_ids(conn))
    t12b = bearer._letter_to_lord(conn, STEWARD, pid, "officer_digest", ["f."],
                                  {"office": "steward"})
    pe.set_state(conn, pe.load_letter(conn, t12b), "read")
    bearer.claim(conn, "geld", t12b)
    quiet(bearer.sweep, conn, pid, [syn("probe:g12", "geld", ref={"qualified_key": "geld"})],
          today, now0)
    check("I12 an own-letter kind is never held on a letter already read",
          "probe:g12" not in bearer.held_ids(conn))

    # 2 the digest is written in the evening and takes the day's facts
    clean_finance()
    matters.save_matters_state(conn, {})
    quiet(matters.refresh_holds, conn, pid)
    os.environ["SOVEREIGN_NO_LLM"] = "0"
    # CONTRACT CHANGE (opening pace, user 11-24; deliberate): on day one the evening digest waits for
    # day 2 (db/opening_pace.py, opening_pace_probe C). This section is about the evening, so it runs
    # a month past the pace.
    t2 = today + 30
    try:
        morning = t2 * 1440 + 540
        quiet(bearer.sweep, conn, pid, [syn("probe:m1", "arrears", line="wages stand owing")],
              t2, morning)
        l_a = pe.load_letter(conn, (bearer._load(conn)["holds"].get("probe:m1") or {}).get("letter") or "")
        wa = ((l_a or {}).get("draft") or {}).get("write_after")
        check("I2 a digest minted in the morning is written in the EVENING (write_after 17:00)",
              wa == t2 * 1440 + 17 * 60, str(wa))
        quiet(bearer.sweep, conn, pid, [syn("probe:m1", "arrears", line="wages stand owing"),
                                        syn("probe:m2", "stalled_work", line="the hall roof stalls")],
              t2, morning + 120)
        l_b = pe.load_letter(conn, (bearer._load(conn)["holds"].get("probe:m2") or {}).get("letter") or "")
        check("I2 a later matter the same day joins the SAME unwritten digest",
              bool(l_a) and bool(l_b) and l_a["id"] == l_b["id"]
              and len((l_b.get("draft") or {}).get("facts") or []) == 2)
        pay = word._draft_payload(conn, pid, l_b)
        check("I2 the drafter's payload is built from the letter as it stands now (both facts)",
              "roof stalls" in str(pay) and "wages stand owing" in str(pay))
        with word._LOCK:
            word._plot_drafting.add(l_b["id"])
        check("I2 a digest in the drafter's hands takes no more facts (in_flight)",
              word.in_flight(l_b["id"]))
        quiet(bearer.sweep, conn, pid, [syn("probe:m1", "arrears", line="wages stand owing"),
                                        syn("probe:m2", "stalled_work", line="the hall roof stalls"),
                                        syn("probe:m3", "wreck", line="a wreck on the shore")],
              t2, morning + 600)
        l_c = pe.load_letter(conn, (bearer._load(conn)["holds"].get("probe:m3") or {}).get("letter") or "")
        with word._LOCK:
            word._plot_drafting.discard(l_b["id"])
        check("I2 ...they start TOMORROW's, written tomorrow evening",
              bool(l_c) and l_c["id"] != l_b["id"]
              and (l_c.get("draft") or {}).get("write_after") == (t2 + 1) * 1440 + 17 * 60,
              str((l_c or {}).get("draft")))
        check("I2 the drafter skips a digest before its hour (wired)",
              "write_after" in open(os.path.join(here, "word.py"), encoding="utf-8").read())
    finally:
        os.environ["SOVEREIGN_NO_LLM"] = "1"
    # under NO_LLM the marker body stands at once, yet the day's facts still ride ONE letter
    clean_finance()
    matters.save_matters_state(conn, {})
    quiet(matters.refresh_holds, conn, pid)
    quiet(bearer.sweep, conn, pid, [syn("probe:n1", "arrears")], today, now0)
    quiet(bearer.sweep, conn, pid, [syn("probe:n1", "arrears"), syn("probe:n2", "stalled_work")],
          today, now0 + 30)
    hh_ = bearer._load(conn)["holds"]
    check("I2 under NO_LLM two matters of one day still ride ONE letter (no letter per matter)",
          bool(hh_.get("probe:n1")) and hh_["probe:n1"]["letter"] == (hh_.get("probe:n2") or {}).get("letter"),
          str(hh_))

    # ===================================================================== G
    print("\n--- G: gossip ---")
    kin = sorted(word._kin(conn, pid))
    near = set(kin) | {c for c, _r in bearer._council(conn, pid)} | {pid}
    stranger = next((r[0] for r in rows(
        conn, "MATCH (c:Character) WHERE NOT coalesce(c.is_dead, false) "
              "RETURN c.id ORDER BY c.id") if r[0] not in near), "")
    check("G a deed about a stranger is not carried up to the lord",
          bool(stranger) and not bearer.concerns_lord(conn, pid, {stranger}))
    check("G ...one that names the lord is", bearer.concerns_lord(conn, pid, {stranger, pid}))
    if kin:
        check("G ...one about his kin is", bearer.concerns_lord(conn, pid, {kin[0]}))
    hh = [c for c, _r in bearer._council(conn, pid)]
    if hh:
        check("G ...one about his household is", bearer.concerns_lord(conn, pid, {hh[0]}))
    check("G ...and one with no cast is not", not bearer.concerns_lord(conn, pid, set()))


main_()
print(f"\n{len(PASSED)} passed, {len(FAILED)} failed")
if FAILED:
    for f in FAILED:
        print("FAILED:", f)
    sys.exit(1)
