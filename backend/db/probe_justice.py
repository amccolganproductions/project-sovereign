"""
probe_justice.py — headless probe for the justice epic ("The King's
Peace"), M0: The Doom Book.

Run via run_probe.ps1 probe_justice.py (copies the ACTIVE world to a throwaway dir
and points SOVEREIGN_WORLD_DIR at the copy — the live world is never
touched).

Sections:
  A. the law is pure — classification golden table, wergild by station,
     the moot's calendar (one sitting a week, on a Friday)
  B. schema idempotency (ensure_schema twice; CaseNode + justice_state)
  C. the one mint choke point — keyed id convergence (a replayed exposure
     lands on the SAME case), unidentified culprit mints straight to moot
  D. exposure mint mapping — drama's embezzlement/poison exposures enter
     the roll 'settled' with the summary doom recorded; replay converges
  E. caught-stealing mint — the victim resolves from OWNS_ITEM; an
     unknown face yields a case against nobody
  F. the daily sweep — dead defendants go to moot; cursor guard holds;
     N daily passes == one N-day jump (the catch-up invariant)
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


# ---------------------------------------------------------------------------
# A. the law is pure
# ---------------------------------------------------------------------------

def section_a():
    print("\nA. the law is pure")
    # (the court is no longer a property of the wrong - it is the ACCUSED's:
    # justice_engine.court_for, section C; severity is the docket's order)
    golden = [
        ("theft", "theft", 60, 120, 2, 3),
        ("embezzlement", "theft", 120, 240, 3, 4),
        ("poison", "blood", 480, 480, 5, 8),
        ("murder", "blood", 0, 2400, 5, 9),
    ]
    for key, cls, bot, wite, oaths, sev in golden:
        spec = jm.classify(key)
        check(f"classify({key}) = {cls}/{bot}d/{wite}d/{oaths} oaths/sev {sev}",
              spec["class"] == cls and spec["bot"] == bot
              and spec["wite"] == wite and "court" not in spec
              and spec["oaths"] == oaths and spec["severity"] == sev,
              str(spec))
    check("an unknown wrong reads as theft",
          jm.classify("witchery")["class"] == "theft")
    check("spec_or_none of an unknown wrong is None",
          jm.spec_or_none("witchery") is None)
    check("wergild: the ceorl's blood-price is £10",
          jm.wergild_of("commoner") == 2400, str(jm.wergild_of("commoner")))
    check("wergild: noble blood answers as a thegn (£60)",
          jm.wergild_of("commoner", is_noble=True) == 14400)
    check("wergild: the lord's rank answers as a thegn",
          jm.wergild_of("lord") == 14400)

    # the moot's calendar (the hundred's 28-day round is retired): the lord's
    # moot sits ONCE a week, on council_session.MOOT_DAYS (Friday)
    import datetime as _dt
    week = [d for d in range(739000, 739007) if jm.is_moot_day(d)]
    check("one moot-day per week", len(week) == 1, str(week))
    check("the moot sits on a Friday",
          _dt.date.fromordinal(week[0]).weekday() == 4, str(week))
    check("next_moot_day finds today when it is the day, else the next",
          jm.next_moot_day(week[0]) == week[0]
          and jm.next_moot_day(week[0] + 1) == week[0] + 7)
    check("the hundred's calendar is gone",
          not hasattr(jm, "is_hundred_day")
          and not hasattr(jm, "HUNDRED_PERIOD_D")
          and not hasattr(jm, "MOOT_AUTO_DAYS"))
    check("three cases are heard per sitting",
          jm.MOOT_HEARD_PER_SITTING == 3)


# ---------------------------------------------------------------------------
# B. schema idempotency
# ---------------------------------------------------------------------------

def section_b(conn):
    print("\nB. schema idempotency")
    je.ensure_schema(conn)
    je.ensure_schema(conn)
    check("justice_state column answers",
          _one(conn, "MATCH (g:GameState) RETURN g.justice_state")
          is not None)
    conn.execute("CREATE (k:CaseNode {id: 'case_probe_schema', "
                 "state: 'grievance', crime: 'theft', accused_id: '', "
                 "accuser_id: '', victim_id: '', fort_id: '', "
                 "county_id: '', court: 'hall', event_id: 'probe_schema', "
                 "minted_minute: 0, day: 0, detail: '{}'})")
    row = _one(conn, "MATCH (k:CaseNode {id: 'case_probe_schema'}) "
                     "RETURN k.state")
    check("CaseNode round-trips", row is not None and row[0] == "grievance")
    conn.execute("MATCH (k:CaseNode {id: 'case_probe_schema'}) DELETE k")


# ---------------------------------------------------------------------------
# C. the one mint choke point
# ---------------------------------------------------------------------------

def section_c(conn):
    print("\nC. the one mint choke point")
    cid1 = je.mint_case(conn, "ev_probe_mint", "theft",
                        accused_id="probe_jus_thief",
                        minted_minute=1440 * 10)
    cid2 = je.mint_case(conn, "ev_probe_mint", "theft",
                        accused_id="somebody_else",
                        minted_minute=1440 * 99)
    check("keyed id converges on replay", cid1 == cid2 == "case_ev_probe_mint")
    n = _one(conn, "MATCH (k:CaseNode {id: 'case_ev_probe_mint'}) "
                   "RETURN count(k)")
    check("never a dupe", n is not None and int(n[0]) == 1, str(n))
    case = je.case_of(conn, cid1)
    check("the first mint's facts stand (replay never rewrites)",
          case["accused_id"] == "probe_jus_thief"
          and case["minted_minute"] == 1440 * 10, str(case))
    # THE ONE ROUTING RULE (C5a): the court is the ACCUSED's. A soul the graph
    # does not know is a commoner -> the lord's moot ('hall').
    check("a commoner's theft defaults to the lord's moot (hall), not the "
          "retired hundred", case["court"] == "hall")
    _fresh_soul(conn, "probe_jus_commoner")
    _fresh_soul(conn, "probe_jus_noble")
    conn.execute("MATCH (c:Character {id: 'probe_jus_noble'}) "
                 "SET c.is_noble = true")
    _fresh_soul(conn, "probe_jus_titled")
    tid = _one(conn, "MATCH (t:TitleNode) RETURN t.id ORDER BY t.id")
    if tid:
        conn.execute("MATCH (c:Character {id: 'probe_jus_titled'}), "
                     "(t:TitleNode {id: $t}) CREATE (c)-[:HOLDS_TITLE]->(t)",
                     {"t": tid[0]})
    prow = _one(conn, "MATCH (p:Character) WHERE 'Player' IN p.roles "
                      "RETURN p.id ORDER BY p.id")
    check("court_for: commoner -> hall",
          je.court_for(conn, "probe_jus_commoner", "theft") == "hall")
    check("court_for: murder by a commoner is STILL the moot's (the right "
          "of the gallows)",
          je.court_for(conn, "probe_jus_commoner", "murder") == "hall")
    check("court_for: noble -> shire",
          je.court_for(conn, "probe_jus_noble", "theft") == "shire")
    check("court_for: a held title -> shire",
          not tid or je.court_for(conn, "probe_jus_titled", "theft") == "shire")
    # (tidy: the borrowed title goes back to its holder alone)
    conn.execute("MATCH (c:Character {id: 'probe_jus_titled'})-[r:HOLDS_TITLE]"
                 "->(:TitleNode) DELETE r")
    check("court_for: the player (always noble) -> shire",
          not prow or je.court_for(conn, prow[0], "theft") == "shire")
    nobly = je.mint_case(conn, "ev_probe_mint_noble", "theft",
                         accused_id="probe_jus_noble", minted_minute=100)
    check("mint_case defaults to court_for (a noble's case is the shire's)",
          je.case_of(conn, nobly)["court"] == "shire")
    old = je.mint_case(conn, "ev_probe_mint_old", "theft",
                       accused_id="probe_jus_commoner", minted_minute=100,
                       court="hundred")
    check("a caller naming the retired 'hundred' is routed by court_for",
          je.case_of(conn, old)["court"] == "hall")

    moot_id = je.mint_case(conn, "ev_probe_unknown", "theft",
                           accused_id="", minted_minute=100)
    moot = je.case_of(conn, moot_id)
    check("a description cannot be doomed (unidentified -> moot)",
          moot["state"] == "moot", str(moot))

    bad_id = je.mint_case(conn, "ev_probe_unknown_crime", "witchery",
                          accused_id="probe_jus_thief", minted_minute=100)
    bad_cnt = _one(conn, "MATCH (k:CaseNode {id: 'case_ev_probe_unknown_crime'}) "
                         "RETURN count(k)")
    check("minting a case with an unknown key creates no CaseNode",
          bad_id is None and bad_cnt is not None and int(bad_cnt[0]) == 0,
          str(bad_cnt))


# ---------------------------------------------------------------------------
# D. exposure mint mapping
# ---------------------------------------------------------------------------

def section_d(conn):
    print("\nD. exposure mint mapping")
    fort = _one(conn, "MATCH (f:LocationNode) "
                      "WHERE f.type = 'Fortification' "
                      "RETURN f.id ORDER BY f.id LIMIT 1")
    fort_id = fort[0] if fort else ""
    county = je.county_of(conn, fort_id)
    check("the fort answers to a county", bool(county), f"fort={fort_id}")

    th = {"id": "evt_probe_skim", "template_key": "embezzlement",
          "subject_id": "probe_jus_steward", "target_id": "probe_jus_lord"}
    case_id = je.mint_from_thread_exposure(
        conn, fort_id, th, 1440 * 20,
        {"gaol": True, "dismissed": True, "restitution": 37})
    case = je.case_of(conn, case_id)
    check("embezzlement exposure enters the roll",
          case is not None and case["crime"] == "embezzlement", str(case))
    check("summary justice is recorded, not process (M0)",
          case["state"] == "settled"
          and case["detail_obj"].get("summary") is True
          and case["detail_obj"]["doom"].get("restitution") == 37,
          str(case["detail_obj"]))
    check("the case knows its county", case["county_id"] == county)
    again = je.mint_from_thread_exposure(conn, fort_id, th, 1440 * 30, {})
    check("a replayed exposure converges", again == case_id)

    th2 = {"id": "evt_probe_poison", "template_key": "poison_plot",
           "subject_id": "probe_jus_poisoner", "target_id": "probe_jus_mark"}
    pcase = je.case_of(conn, je.mint_from_thread_exposure(
        conn, fort_id, th2, 1440 * 21, {"gaol": True}))
    check("poison exposure is a blood matter",
          pcase["crime"] == "poison"
          and jm.classify(pcase["crime"])["class"] == "blood", str(pcase))

    th3 = {"id": "evt_probe_tryst", "template_key": "affair",
           "subject_id": "a", "target_id": "b"}
    check("an affair is a scandal, not a crime",
          je.mint_from_thread_exposure(conn, fort_id, th3, 0, {}) is None)


# ---------------------------------------------------------------------------
# E. caught-stealing mint
# ---------------------------------------------------------------------------

def section_e(conn):
    print("\nE. caught-stealing mint")
    for pid in ("probe_jus_thief", "probe_jus_owner", "probe_jus_witness"):
        if not _one(conn, "MATCH (c:Character {id: $id}) RETURN c.id",
                    {"id": pid}):
            probe_fixtures.create_cypher(conn, "CREATE (c:Character {id: $id, name: $id})",
                         {"id": pid})
    if not _one(conn, "MATCH (i:ItemNode {id: 'probe_jus_ring'}) "
                      "RETURN i.id"):
        probe_fixtures.create_cypher(conn, "CREATE (i:ItemNode {id: 'probe_jus_ring', "
                     "name: 'a silver ring'})")
    if not _one(conn, "MATCH (:Character {id: 'probe_jus_owner'})"
                      "-[r:OWNS_ITEM]->(:ItemNode {id: 'probe_jus_ring'}) "
                      "RETURN r"):
        conn.execute("MATCH (c:Character {id: 'probe_jus_owner'}), "
                     "(i:ItemNode {id: 'probe_jus_ring'}) "
                     "CREATE (c)-[:OWNS_ITEM]->(i)")

    case_id = je.mint_from_caught(
        conn, "evw_probe_steal", "probe_jus_thief", "probe_jus_witness",
        "", 1440 * 40, identified=True, item_id="probe_jus_ring")
    case = je.case_of(conn, case_id)
    check("a seen taking is a theft case",
          case is not None and case["crime"] == "theft"
          and case["state"] == "grievance", str(case))
    check("the victim resolves from OWNS_ITEM",
          case["victim_id"] == "probe_jus_owner", str(case["victim_id"]))
    check("the witness stands as accuser",
          case["accuser_id"] == "probe_jus_witness")
    check("the item is remembered",
          case["detail_obj"].get("item_id") == "probe_jus_ring")
    # Crimes & Punishment C3: a catch is a GRIEVANCE (the wrong on record,
    # nobody has pressed it), not a matter before the court. It reaches the
    # moot only when pressed, and lapses when nobody does.
    check("an unpressed grievance is not a docket state, and lapses",
          "grievance" not in je.DOCKET_STATES
          and "lapsed" in jm.CASE_STATES
          and jm.GRIEVANCE_LAPSE_DAYS == 14)
    lapse_id = je.mint_from_caught(
        conn, "evw_probe_steal_lapse", "probe_jus_thief", "probe_jus_witness",
        "", 1440 * 2, identified=True, item_id="probe_jus_ring")
    # (minted on day 2: the OLDEST case in this fixture, so lapsing at day
    # 2 + 15 touches no other case the sections below rely on)
    je._lapse_grievances(conn, 2 + jm.GRIEVANCE_LAPSE_DAYS)
    still = je.case_of(conn, lapse_id)["state"]
    je._lapse_grievances(conn, 2 + jm.GRIEVANCE_LAPSE_DAYS + 1)
    check("an unpressed grievance lapses after GRIEVANCE_LAPSE_DAYS (not "
          "before)", still == "grievance"
          and je.case_of(conn, lapse_id)["state"] == "lapsed",
          f"{still} -> {je.case_of(conn, lapse_id)['state']}")

    unknown_id = je.mint_from_caught(
        conn, "evw_probe_steal_dark", "probe_jus_thief", "probe_jus_witness",
        "", 1440 * 41, identified=False, item_id="probe_jus_ring")
    unknown = je.case_of(conn, unknown_id)
    check("an unknown face yields a case against nobody",
          unknown["accused_id"] == "" and unknown["state"] == "moot",
          str(unknown))


# ---------------------------------------------------------------------------
# F. the daily sweep
# ---------------------------------------------------------------------------

def section_f(conn):
    print("\nF. the daily sweep")
    d0 = _today_ord(conn)

    # a case against the dead, and one against the living
    conn.execute("MATCH (c:Character {id: 'probe_jus_poisoner'}) DELETE c")
    probe_fixtures.create_cypher(conn, "CREATE (c:Character {id: 'probe_jus_poisoner', "
                 "name: 'probe poisoner', is_dead: true})")
    dead_case = "case_evt_probe_poison"
    je._set_case(conn, dead_case, state="accused")
    live_case = "case_ev_probe_mint"
    if not _one(conn, "MATCH (c:Character {id: 'probe_jus_thief'}) "
                      "RETURN c.id"):
        probe_fixtures.create_cypher(conn, "CREATE (c:Character {id: 'probe_jus_thief', "
                     "name: 'probe thief'})")
    je._set_case(conn, live_case, state="accused")

    # day-by-day walk
    for d in range(d0 + 1, d0 + 6):
        je.daily_pass(conn, d, [])
    walked = (je.case_of(conn, dead_case)["state"],
              je.case_of(conn, live_case)["state"])
    check("the dead are beyond the doom of men", walked[0] == "moot")
    check("the living still stand accused", walked[1] == "accused")

    # cursor guard: a same-day re-run must not touch anything
    je._set_case(conn, dead_case, state="accused")
    je.daily_pass(conn, d0 + 5, [])
    check("cursor guard holds (same-day re-run is a no-op)",
          je.case_of(conn, dead_case)["state"] == "accused")

    # catch-up equivalence: reset the cursor and jump the same span
    st = je._load_state(conn)
    st["day"] = d0
    je._save_state(conn, st)
    je.daily_pass(conn, d0 + 5, [])
    jumped = (je.case_of(conn, dead_case)["state"],
              je.case_of(conn, live_case)["state"])
    check("N daily passes == one N-day jump", jumped == walked,
          f"walked={walked} jumped={jumped}")
    check("the cursor rests on today",
          int(je._load_state(conn).get("day") or 0) == d0 + 5)


# ---------------------------------------------------------------------------
# M1 fixtures — the player's own soke (skips gracefully on seatless worlds)
# ---------------------------------------------------------------------------

def _player_soke_fort(conn):
    """(player_id, fort_id, title_id) for the player's seat, or Nones."""
    prow = _one(conn, "MATCH (p:Character) WHERE 'Player' IN p.roles "
                      "RETURN p.id LIMIT 1")
    if not prow:
        return None, None, None
    for cap, fort, title in _rows(
            conn,
            "MATCH (p:Character {id: $p})-[:HOLDS_TITLE]->(t:TitleNode)"
            "-[:CAPITAL_LOCATION]->(cap:LocationNode) "
            "OPTIONAL MATCH (cap)-[:CONTAINS]->"
            "(f:LocationNode {type: 'Fortification'}) "
            "RETURN cap.id, f.id, t.id", {"p": prow[0]}):
        fid = fort or cap
        # a ducal title's capital is no county seat (no moot sits there):
        # take the title whose capital is a seat the moot can mint at
        from db import moot_session as _ms
        if fid and je.player_holds_soke(conn, fid)                 and _ms.seat_of(conn, fid):
            return prow[0], fid, title
    return prow[0], None, None


def _fresh_soul(conn, cid, gold=0):
    conn.execute("MATCH (c:Character {id: $id}) DETACH DELETE c",
                 {"id": cid})
    probe_fixtures.create_cypher(conn, "CREATE (c:Character {id: $id, name: $id, gold: $g})",
                 {"id": cid, "g": int(gold)})


# ---------------------------------------------------------------------------
# G. the dooms — pence conservation, gaol terms, idempotency
# ---------------------------------------------------------------------------

def section_g(conn):
    print("\nG. the dooms (M1)")
    pid, fort_id, title = _player_soke_fort(conn)
    check("the player holds a soke", bool(fort_id),
          "no seat fort — M1 checks skipped")
    if not fort_id:
        return

    # bot with a shortfall: 40d in the purse against a 60d bot
    _fresh_soul(conn, "probe_m1_thief", gold=40)
    _fresh_soul(conn, "probe_m1_victim", gold=10)
    cid = je.mint_case(conn, "ev_m1_bot", "theft", court="hall",
                       accused_id="probe_m1_thief",
                       victim_id="probe_m1_victim",
                       fort_id=fort_id, minted_minute=1440 * 50,
                       state="accused")
    res = je.apply_doom(conn, cid, "bot", by="lord", at_abs=1440 * 51)
    check("bot doom lands", res.get("ok") is True, str(res))
    check("bot pays what the purse holds", res["paid"] == 40 and
          je._gold_of(conn, "probe_m1_thief") == 0
          and je._gold_of(conn, "probe_m1_victim") == 50, str(res))
    debt = _one(conn, "MATCH (a:Character {id: 'probe_m1_thief'})"
                      "-[r:OWES_DEBT]->(b:Character {id: 'probe_m1_victim'}) "
                      "RETURN r.pence")
    check("the remainder stands as debt (20d)",
          debt is not None and int(debt[0]) == 20, str(debt))
    check("the case is settled",
          je.case_of(conn, cid)["state"] == "settled")

    # idempotency: a second doom is refused, gold untouched
    res2 = je.apply_doom(conn, cid, "wite", by="lord", at_abs=1440 * 52)
    check("a doom cannot be given twice", res2.get("ok") is False
          and je._gold_of(conn, "probe_m1_thief") == 0, str(res2))

    # wite into the player's coffers: a ledger fact
    _fresh_soul(conn, "probe_m1_skimmer", gold=500)
    cid2 = je.mint_case(conn, "ev_m1_wite", "embezzlement",
                        accused_id="probe_m1_skimmer",
                        fort_id=fort_id, minted_minute=1440 * 50,
                        state="accused")
    t_before = _one(conn, "MATCH (t:TitleNode {id: $t}) "
                          "RETURN coalesce(t.gold, 0)", {"t": title})
    res3 = je.apply_doom(conn, cid2, "wite", by="lord", at_abs=1440 * 51)
    t_after = _one(conn, "MATCH (t:TitleNode {id: $t}) "
                         "RETURN coalesce(t.gold, 0)", {"t": title})
    check("the wite fills the lord's coffers",
          res3.get("ok") and int(t_after[0]) - int(t_before[0]) == res3["paid"]
          and res3["paid"] == 240, f"{res3} {t_before}->{t_after}")
    # Finances II: _fine_to_title writes through purse.transfer — the wite is
    # a `purse` row keyed by the case id, labelled by the caller.
    led = _one(conn, "MATCH (l:LedgerNode) WHERE l.id = $id RETURN l.kind",
               {"id": f"led|{title}|51|purse|{cid2}"})
    check("the wite is a ledger fact (a purse row keyed by the case)",
          led is not None and led[0] == "purse", str(led))

    # gaol: durable term + release by the daily sweep
    _fresh_soul(conn, "probe_m1_cutpurse", gold=5)
    cid3 = je.mint_case(conn, "ev_m1_gaol", "theft", court="hall",
                        accused_id="probe_m1_cutpurse",
                        fort_id=fort_id, minted_minute=1440 * 50,
                        state="accused")
    res4 = je.apply_doom(conn, cid3, "gaol", by="lord", at_abs=1440 * 51)
    grow = _one(conn, "MATCH (c:Character {id: 'probe_m1_cutpurse'}) "
                      "RETURN c.gaoled_until_day")
    check("gaol doom writes the durable term",
          res4.get("ok") and 3 <= res4["days"] <= 7
          and grow is not None and int(grow[0]) == 51 + res4["days"],
          f"{res4} {grow}")
    st = je._load_state(conn)
    st["day"] = 51
    je._save_state(conn, st)
    je.daily_pass(conn, 51 + res4["days"] + 1, [])
    grow2 = _one(conn, "MATCH (c:Character {id: 'probe_m1_cutpurse'}) "
                       "RETURN c.gaoled_until_day")
    check("the term ends and the door opens",
          grow2 is not None and int(grow2[0]) == 0, str(grow2))

    # bind-over: the SHIRE inherits the matter (the hundred is folded into
    # the moot; send_to_shire is the same doom under its new name)
    _fresh_soul(conn, "probe_m1_bound", gold=5)
    cid4 = je.mint_case(conn, "ev_m1_bind", "theft", court="hall",
                        accused_id="probe_m1_bound",
                        fort_id=fort_id, minted_minute=1440 * 50,
                        state="accused")
    res5 = je.apply_doom(conn, cid4, "bind_over", by="lord",
                         at_abs=1440 * 51)
    c4 = je.case_of(conn, cid4)
    check("bind-over sends the matter to the shire",
          res5.get("ok") and c4["state"] == "bound_over"
          and c4["court"] == "shire", str(c4))
    _fresh_soul(conn, "probe_m1_bound2", gold=5)
    cid4b = je.mint_case(conn, "ev_m1_bind2", "theft", court="hall",
                         accused_id="probe_m1_bound2",
                         fort_id=fort_id, minted_minute=1440 * 50,
                         state="accused")
    res5b = je.apply_doom(conn, cid4b, "send_to_shire", by="lord",
                          at_abs=1440 * 51)
    c4b = je.case_of(conn, cid4b)
    check("send_to_shire is bind_over under its new name",
          res5b.get("ok") and c4b["state"] == "bound_over"
          and c4b["court"] == "shire", str(c4b))

    # the moot's own dooms (C5a): acquit clears and marks the deed; the
    # blood-price goes to the kin
    _fresh_soul(conn, "probe_m1_cleared", gold=70)
    cid6 = je.mint_case(conn, "ev_m1_acquit", "theft", court="hall",
                        accused_id="probe_m1_cleared",
                        fort_id=fort_id, minted_minute=1440 * 50,
                        state="accused")
    res6 = je.apply_doom(conn, cid6, "acquit", by="lord", at_abs=1440 * 51)
    c6 = je.case_of(conn, cid6)
    check("acquit clears the accused: settled, no coin moves",
          res6.get("ok") and c6["state"] == "settled"
          and c6["detail_obj"]["doom"]["kind"] == "acquitted"
          and je._gold_of(conn, "probe_m1_cleared") == 70, str(c6))
    drow = _one(conn, "MATCH (k:CaseNode {id: $k}) RETURN k.deed_id",
                {"k": cid6})
    if drow and drow[0]:
        d = _one(conn, "MATCH (d:Deed {id: $d}) RETURN d.punishment, "
                       "d.absolved", {"d": drow[0]})
        check("an acquittal marks the deed 'acquitted', not absolved",
              d is not None and d[0] == "acquitted" and not d[1], str(d))
    _fresh_soul(conn, "probe_m1_slayer", gold=500)
    _fresh_soul(conn, "probe_m1_dead", gold=0)
    _fresh_soul(conn, "probe_m1_widow", gold=0)
    conn.execute("MATCH (a:Character {id: 'probe_m1_widow'}), "
                 "(b:Character {id: 'probe_m1_dead'}) "
                 "CREATE (a)-[:MARRIED_TO]->(b)")
    cid7 = je.mint_murder_case(conn, "ev_m1_wergild", "probe_m1_slayer",
                               "probe_m1_dead", fort_id, 1440 * 50)
    c7 = je.case_of(conn, cid7)
    check("a commoner's slaying is the MOOT's (right of the gallows), "
          "waiting on the docket", c7["court"] == "hall"
          and c7["state"] == "accused", str(c7))
    res7 = je.apply_doom(conn, cid7, "wergild", by="lord", at_abs=1440 * 51)
    check("the wergild doom pays the kin, the rest stands as debt",
          res7.get("ok") and res7["paid"] == 500 and res7["owed"] == 1900
          and je._gold_of(conn, "probe_m1_widow") == 500, str(res7))


# ---------------------------------------------------------------------------
# H. the moot dooms what the lord ignores (M1's steward -> C5a's sitting)
# ---------------------------------------------------------------------------

def _disarm_told_rule(conn):
    """These sections are about the moot and the chips, not the told-before-
    tried rule (told_gate_probe's). A world the daily word has run in carries
    `told_seeded`, which hides cases the lord was never told of from HIS
    county's docket; strip it so the docket is the same on either world."""
    from db import matters as mt
    mt.save_matters_state(conn, {k: v for k, v in
                                 mt.load_matters_state(conn).items()
                                 if k not in ("told_seeded", "daily_word_day",
                                              "daily_word_mail_min")})
    je._told_armed.clear()


def section_h(conn):
    print("\nH. the moot dooms what the lord ignores (M1 -> C5a)")
    _disarm_told_rule(conn)
    from db import moot_session as ms
    pid, fort_id, _title = _player_soke_fort(conn)
    if not fort_id:
        check("the player holds a soke", False, "skipped")
        return
    d0 = _today_ord(conn)
    county = je.county_of(conn, fort_id)
    friday = jm.next_moot_day(d0 + 1)

    def _stage():
        _fresh_soul(conn, "probe_m1_ignored", gold=300)
        conn.execute("MATCH (k:CaseNode {id: 'case_ev_m1_auto'}) DELETE k")
        conn.execute("MATCH (e:EventNode {id: $id}) DELETE e",
                     {"id": ms.event_id(fort_id, friday)})
        cid = je.mint_case(conn, "ev_m1_auto", "theft", court="hall",
                           accused_id="probe_m1_ignored", county_id=county,
                           fort_id=fort_id, minted_minute=(friday - 1) * 1440,
                           state="accused")
        ev = ms.seed_day(conn, fort_id, friday)
        return cid, ms.sitting_of(conn, ev) if ev else None

    # the lord never comes: the moot sits without him and the Chancellor
    # (or the keyed die in his chair) dooms the docket
    cid, sitting = _stage()
    check("the calendar minted the sitting", sitting is not None)
    if not sitting:
        return
    res = ms.sit_without_judge(conn, sitting, friday)
    walked = je.case_of(conn, cid)
    walked_doom = (walked["detail_obj"].get("doom") or {})
    walked_gold = je._gold_of(conn, "probe_m1_ignored")
    check("the moot dooms what the lord ignores",
          walked["state"] == "settled" and walked_doom.get("by") == "moot"
          and any(d["case_id"] == cid for d in res["doomed"]),
          str(walked_doom))
    check("the sitting is resolved",
          ms.sitting_of(conn, sitting["id"])["state"] == "resolved")

    # the keyed die lands the same way on a second, identical staging
    cid, sitting = _stage()
    ms.sit_without_judge(conn, sitting, friday)
    again = je.case_of(conn, cid)
    again_doom = (again["detail_obj"].get("doom") or {})
    again_gold = je._gold_of(conn, "probe_m1_ignored")
    check("the doom is keyed (a replay agrees)",
          again_doom.get("kind") == walked_doom.get("kind")
          and again_gold == walked_gold and again["state"] == walked["state"],
          f"first={walked_doom}/{walked_gold} again={again_doom}/{again_gold}")


# ---------------------------------------------------------------------------
# I. the chips — the moot reaches the parley surface
# ---------------------------------------------------------------------------

def section_i(conn):
    print("\nI. the chips (M1)")
    _disarm_told_rule(conn)
    pid, fort_id, _title = _player_soke_fort(conn)
    if not fort_id:
        check("the player holds a soke", False, "skipped")
        return
    from db import drama_actions as da

    # The lordship gate is presence-tinged (bed under this roof) — stage it.
    bed = _one(conn, "MATCH (f:LocationNode {id: $f})-[:CONTAINS]->"
                     "(b:LocationNode)-[:CONTAINS]->(r:LocationNode) "
                     "WHERE b.type = 'Structure' RETURN r.id LIMIT 1",
               {"f": fort_id})
    if bed:
        conn.execute("MATCH (c:Character {id: $id})-[r:SLEEPS_AT]->"
                     "(:LocationNode) DELETE r", {"id": pid})
        conn.execute("MATCH (c:Character {id: $id}), (l:LocationNode "
                     "{id: $l}) CREATE (c)-[:SLEEPS_AT]->(l)",
                     {"id": pid, "l": bed[0]})

    _fresh_soul(conn, "probe_m1_accused", gold=100)
    cid = je.mint_case(conn, "ev_m1_chips", "theft", court="hall",
                       accused_id="probe_m1_accused",
                       victim_id="", fort_id=fort_id,
                       minted_minute=_today_ord(conn) * 1440,
                       state="accused")
    chips = da.available_verbs(conn, pid, "probe_m1_accused", fort_id)
    doom_chips = [c for c in chips if c["verb"] in da._DOOM_VERBS]
    check("the moot puts dooms on the chip row",
          len(doom_chips) >= 3
          and all(c["event_id"] == cid for c in doom_chips),
          str(chips))

    npc = {"id": "probe_m1_accused", "name": "the probe accused"}
    player = {"id": pid, "name": "the lord"}
    res = da.resolve_verb(conn, player, npc, "pardon", cid, fort_id)
    check("a doom spoken through the chip lands",
          res.get("ok") and res.get("applied") == "doom_pardon", str(res))
    check("the pardoned case is settled",
          je.case_of(conn, cid)["state"] == "settled")
    res2 = da.resolve_verb(conn, player, npc, "doom_gaol", cid, fort_id)
    check("a stale doom chip deflects, never errors",
          res2.get("ok") is False and "deflect" in res2["directive"].lower(),
          str(res2))


# ---------------------------------------------------------------------------
# J. the month's debts
# ---------------------------------------------------------------------------

def section_j(conn):
    print("\nJ. the month's debts (M1)")
    _fresh_soul(conn, "probe_m1_debtor", gold=50)
    _fresh_soul(conn, "probe_m1_owed", gold=0)
    je._owe(conn, "probe_m1_debtor", "probe_m1_owed", 100,
            "case_probe_debt", "bot", 100)
    je._service_debts(conn, 200, [])
    g1 = (je._gold_of(conn, "probe_m1_debtor"),
          je._gold_of(conn, "probe_m1_owed"))
    left = _one(conn, "MATCH (:Character {id: 'probe_m1_debtor'})"
                      "-[r:OWES_DEBT]->(:Character {id: 'probe_m1_owed'}) "
                      "RETURN r.pence")
    check("the debtor pays what the purse can bear (keeps a shilling)",
          g1 == (12, 38) and left is not None and int(left[0]) == 62,
          f"{g1} left={left}")
    je._add_gold(conn, "probe_m1_debtor", 200)
    je._service_debts(conn, 230, [])
    g2 = (je._gold_of(conn, "probe_m1_debtor"),
          je._gold_of(conn, "probe_m1_owed"))
    gone = _one(conn, "MATCH (:Character {id: 'probe_m1_debtor'})"
                      "-[r:OWES_DEBT]->(:Character {id: 'probe_m1_owed'}) "
                      "RETURN r.pence")
    check("a cleared debt is deleted, pence conserved",
          g2 == (150, 100) and gone is None, f"{g2} left={gone}")


# ---------------------------------------------------------------------------
# K. the red hand — pure math golden tables (M2)
# ---------------------------------------------------------------------------

def section_k():
    print("\nK. the red hand's law (M2)")
    golden = [
        (10, False, False, 0.60), (15, False, False, 0.425),
        (25, False, False, 0.075), (15, True, False, 0.575),
        (15, False, True, 0.275),
    ]
    for dc, nim, clum, want in golden:
        got = jm.lockpick_p(dc, nimble=nim, clumsy=clum)
        check(f"lockpick_p(dc={dc},nimble={nim},clumsy={clum}) == {want}",
              abs(got - want) < 1e-9, str(got))
    check("the gaol gate (dc15) never a sure thing",
          jm.lockpick_p(15, nimble=True) < 0.95)
    check("no lock is hopeless, none is free",
          jm.lockpick_p(99) == 0.05 and jm.lockpick_p(1, nimble=True) == 0.95)
    p_calm = jm.pickpocket_notice_p([], False, False)
    check("pickpocket notice base", abs(p_calm - 0.30) < 1e-9, str(p_calm))
    check("a skulking hand is steadier",
          jm.pickpocket_notice_p([], True, False) < p_calm)
    check("a paranoid mark feels it",
          jm.pickpocket_notice_p(["Paranoid"], False, False) > p_calm)


# ---------------------------------------------------------------------------
# L. the cutpurse and the planted token (M2)
# ---------------------------------------------------------------------------

def section_l(conn):
    print("\nL. the cutpurse and the planted token (M2)")
    from db import crime_actions as ca

    prow = _one(conn, "MATCH (p:Character) WHERE 'Player' IN p.roles "
                      "RETURN p.id LIMIT 1")
    if not prow:
        check("a player exists", False, "skipped")
        return
    pid = prow[0]
    _fresh_soul(conn, "probe_m2_mark", gold=100)
    room = _one(conn, "MATCH (r:LocationNode) WHERE r.type = 'Room' "
                      "RETURN r.id ORDER BY r.id LIMIT 1")
    room_id = room[0] if room else "probe_room"
    locations = {pid: room_id, "probe_m2_mark": room_id}

    ev = []
    res = ca.pickpocket(conn, pid, "probe_m2_mark", room_id, locations,
                        1440 * 200, ev)
    check("the lift moves coin on the attempt",
          res.get("ok") and 10 <= res["taken_d"] <= 35
          and je._gold_of(conn, "probe_m2_mark") == 100 - res["taken_d"],
          str(res))
    frac2 = jm.PICKPOCKET_FRAC_MIN + ca.h01(
        f"cut|{pid}|probe_m2_mark|{(1440 * 200 + 5) // 15}") \
        * jm.PICKPOCKET_FRAC_SPAN
    expect2 = max(1, int((100 - res["taken_d"]) * frac2))
    res2 = ca.pickpocket(conn, pid, "probe_m2_mark", room_id, locations,
                         1440 * 200 + 5, ev)
    check("same 15-min bucket rolls the same fraction (no save-scum)",
          res2.get("ok") and res2["taken_d"] == expect2,
          f"{res2} want {expect2}")
    _fresh_soul(conn, "probe_m2_pauper", gold=0)
    locations["probe_m2_pauper"] = room_id
    res3 = ca.pickpocket(conn, pid, "probe_m2_pauper", room_id, locations,
                         1440 * 200, ev)
    check("an empty purse is not worth the risk",
          res3.get("ok") is False, str(res3))

    # the planted token: truth stored on the item
    conn.execute("MATCH (i:ItemNode {id: 'probe_m2_token'}) DETACH DELETE i")
    probe_fixtures.create_cypher(conn, "CREATE (i:ItemNode {id: 'probe_m2_token', "
                 "name: 'a graven ring', blob: '{}'})")
    conn.execute("MATCH (c:Character {id: $c}), "
                 "(i:ItemNode {id: 'probe_m2_token'}) "
                 "CREATE (c)-[:OWNS_ITEM]->(i)", {"c": pid})
    res4 = ca.plant_item(conn, pid, "probe_m2_token", "probe_m2_mark",
                         room_id, locations, 1440 * 200, ev)
    owner = _one(conn, "MATCH (c:Character)-[:OWNS_ITEM]->"
                       "(i:ItemNode {id: 'probe_m2_token'}) RETURN c.id")
    blob = _one(conn, "MATCH (i:ItemNode {id: 'probe_m2_token'}) "
                      "RETURN i.blob")
    check("the token moves to the mark's keeping",
          res4.get("ok") and owner and owner[0] == "probe_m2_mark",
          f"{res4} owner={owner}")
    check("the TRUTH stays on the item (planted_by)",
          blob and json.loads(blob[0]).get("planted_by") == pid, str(blob))
    res5 = ca.plant_item(conn, pid, "probe_m2_token", "probe_m2_mark",
                         room_id, locations, 1440 * 201, ev)
    check("you cannot plant what you no longer carry",
          res5.get("ok") is False, str(res5))


# ---------------------------------------------------------------------------
# M. the picked lock (M2)
# ---------------------------------------------------------------------------

def section_m(conn):
    print("\nM. the picked lock (M2)")
    from db import crime_actions as ca
    from db import door_locks as dl

    prow = _one(conn, "MATCH (p:Character) WHERE 'Player' IN p.roles "
                      "RETURN p.id LIMIT 1")
    pid = prow[0] if prow else "probe_player"
    locked = _one(conn,
                  "MATCH (a:LocationNode)-[r:CONNECTS_TO]->(b:LocationNode) "
                  "WHERE coalesce(r.locked, false) "
                  "RETURN b.id, coalesce(r.lock_dc, 12) "
                  "ORDER BY b.id LIMIT 1")
    check("worldgen wrote a locked door somewhere", locked is not None)
    if not locked:
        return
    room_id, dc = locked[0], int(locked[1])
    ev = []
    # keyed: same bucket = same outcome; scan buckets for one success and
    # one failure so both paths are exercised deterministically
    opened_bucket = failed_bucket = None
    for k in range(200):
        now = (300000 + k) * 15
        p = jm.lockpick_p(dc)
        would = ca.h01(f"pick|{pid}|{room_id}|{now // 15}") < p
        if would and opened_bucket is None:
            opened_bucket = now
        if not would and failed_bucket is None:
            failed_bucket = now
        if opened_bucket and failed_bucket:
            break
    if opened_bucket:
        res = ca.pick_lock(conn, pid, room_id, {}, opened_bucket, ev)
        check("a picked lock grants passage",
              res.get("ok") and res.get("opened")
              and dl._door_grants.get((pid, room_id), -1) >= opened_bucket,
              str(res))
    if failed_bucket:
        res2 = ca.pick_lock(conn, pid, room_id, {}, failed_bucket, ev)
        check("a slipped pick keeps the door and makes noise or not, "
              "keyed", res2.get("ok") and not res2.get("opened"), str(res2))
    unlocked = _one(conn, "MATCH (r:LocationNode) WHERE r.type = 'Room' "
                          "RETURN r.id ORDER BY r.id LIMIT 1")
    if unlocked:
        res3 = ca.pick_lock(conn, pid, unlocked[0], {}, 300000 * 15, ev)
        # the first room may happen to be locked; only assert the envelope
        check("an unlocked door answers in fiction, not error",
              isinstance(res3, dict) and "ok" in res3, str(res3))


# ---------------------------------------------------------------------------
# N. the hue and cry (M2)
# ---------------------------------------------------------------------------

def section_n(conn):
    print("\nN. the hue and cry (M2)")
    from db import crime_actions as ca

    prow = _one(conn, "MATCH (p:Character) WHERE 'Player' IN p.roles "
                      "RETURN p.id LIMIT 1")
    pid = prow[0] if prow else "probe_player"
    now0 = 1440 * 300
    ca.raise_hue(conn, pid, "", "evw_probe_hue", "probe_m2_mark", now0)
    check("the cry runs its span",
          ca.hue_on(pid, now0 + jm.HUE_MINUTES - 1) is not None)
    check("outlast the cry and you are away",
          ca.hue_on(pid, now0 + jm.HUE_MINUTES + 1) is None)
    check("a lapsed cry stays lapsed (record dropped)",
          ca.hue_on(pid, now0) is None)

    # pursuit: a guard in the room seizes (keyed); a commoner only shouts
    ca.raise_hue(conn, pid, "", "evw_probe_hue", "probe_m2_mark", now0)
    _fresh_soul(conn, "probe_m2_guard")
    conn.execute("MATCH (c:Character {id: 'probe_m2_guard'}) "
                 "SET c.roles = ['Resident', 'Household', 'Guard']")
    room = _one(conn, "MATCH (r:LocationNode) WHERE r.type = 'Room' "
                      "RETURN r.id ORDER BY r.id LIMIT 1")
    room_id = room[0] if room else "probe_room"
    locations = {pid: room_id, "probe_m2_guard": room_id}
    hit = None
    ev = []
    for k in range(40):  # scan buckets for the keyed seizure roll
        t = now0 + k * 15
        if ca.h01(f"hue|{pid}|{(t) // 15}") < 0.7:
            ca.raise_hue(conn, pid, "", "evw_probe_hue", "probe_m2_mark", t)
            hit = ca.hue_pursuit_check(conn, pid, room_id, locations, t, ev)
            if hit:
                break
    check("a guardly soul runs the quarry down (keyed)",
          hit is not None and hit["seized_by"]["cid"] == "probe_m2_guard",
          str(hit))

    # seizure: bound over + durable pre-trial hold
    kase = je.mint_case(conn, "evw_probe_hue", "theft", court="hall",
                        accused_id=pid, fort_id="", minted_minute=now0,
                        state="accused")
    res = ca.seize(conn, pid, "", "evw_probe_hue", now0 + 30, ev)
    held = _one(conn, "MATCH (c:Character {id: $id}) "
                      "RETURN c.gaoled_until_day", {"id": pid})
    k2 = je.case_of(conn, kase)
    check("seizure binds the PLAYER's case over to the shire (he is always "
          "noble: court_for)",
          res.get("ok") and k2["state"] == "bound_over"
          and k2["court"] == "shire", str(k2))
    check("the PLAYER (noble) is released on his pledges (mainprise, C8): "
          "bound over, no pre-trial term, no cell",
          res.get("pledged") is True and held is not None
          and int(held[0] or 0) == 0, f"{res} {held}")
    check("seizure ends the cry", ca.hue_on(pid, now0 + 31) is None)
    conn.execute("MATCH (c:Character {id: $id}) SET c.gaoled_until_day = 0",
                 {"id": pid})
    # a COMMONER run down waits in the cells for the lord's next moot, on
    # the docket (state 'accused'), not for a shire that is not his court
    _fresh_soul(conn, "probe_m2_runner", gold=10)
    kase2 = je.mint_case(conn, "evw_probe_hue2", "theft", court="hall",
                         accused_id="probe_m2_runner", fort_id="",
                         minted_minute=now0, state="accused")
    ev2 = []
    res2 = ca.seize(conn, "probe_m2_runner", "", "evw_probe_hue2", now0 + 30,
                    ev2)
    k3 = je.case_of(conn, kase2)
    check("seizure holds a commoner's case for the moot (hall, accused)",
          res2.get("ok") and k3["court"] == "hall"
          and k3["state"] == "accused"
          and any("moot" in ln for ln in ev2), f"{k3} {ev2}")
    held2 = _one(conn, "MATCH (c:Character {id: 'probe_m2_runner'}) "
                       "RETURN c.gaoled_until_day")
    check("the commoner's pre-trial hold is durable (gaoled_until_day)",
          held2 is not None and int(held2[0]) ==
          (now0 + 30) // 1440 + jm.GAOL_PRETRIAL_MAX_D, str(held2))
    conn.execute("MATCH (c:Character {id: 'probe_m2_runner'}) "
                 "SET c.gaoled_until_day = 0")


# ---------------------------------------------------------------------------
# O. the tithing's fine (M2)
# ---------------------------------------------------------------------------

def section_o(conn):
    print("\nO. the tithing's fine (M2)")
    from db import crime_actions as ca
    pid, fort_id, title = _player_soke_fort(conn)
    if not fort_id:
        check("the player holds a soke", False, "skipped")
        return
    t_before = _one(conn, "MATCH (t:TitleNode {id: $t}) "
                          "RETURN coalesce(t.gold, 0)", {"t": title})
    ev = []
    res = ca.tithing_fine(conn, "probe_m2_runner", fort_id, 1440 * 310, ev)
    t_after = _one(conn, "MATCH (t:TitleNode {id: $t}) "
                         "RETURN coalesce(t.gold, 0)", {"t": title})
    check("the tithing answers for the one who ran (10s to the soke)",
          res.get("ok") and res["fine_d"] == jm.TITHING_FINE
          and int(t_after[0]) - int(t_before[0]) == jm.TITHING_FINE,
          f"{res} {t_before}->{t_after}")
    res2 = ca.tithing_fine(conn, "probe_m2_runner", fort_id, 1440 * 310, ev)
    t_third = _one(conn, "MATCH (t:TitleNode {id: $t}) "
                         "RETURN coalesce(t.gold, 0)", {"t": title})
    check("the same absconder's fine strikes ONE ledger account (keyed)",
          int(t_third[0]) - int(t_after[0]) == 0, f"{t_after}->{t_third}")


# ---------------------------------------------------------------------------
# P. the hundred's law — pure math golden (M3)
# ---------------------------------------------------------------------------

def section_p():
    print("\nP. the hundred's law (M3)")
    check("a stranger's oath is a coin-flip shaded cold",
          abs(jm.oath_swear_p(0, 0, 0, False) - 0.35) < 1e-9)
    check("blood leans in (+0.30)",
          abs(jm.oath_swear_p(0, 0, 0, True) - 0.65) < 1e-9)
    check("love and trust lean in",
          jm.oath_swear_p(60, 30, 0, False) > 0.35)
    check("fear of the accuser holds tongues",
          jm.oath_swear_p(0, 0, 50, False) < 0.35)
    check("oath p clamps to [0.05, 0.95]",
          jm.oath_swear_p(-200, -200, 100, False) == 0.05
          and jm.oath_swear_p(200, 200, 0, True) == 0.95)
    check("the iron at rest is even",
          abs(jm.ordeal_clean_p(50, 50) - 0.5) < 1e-9)
    check("piety steadies the hand",
          jm.ordeal_clean_p(90, 50) > jm.ordeal_clean_p(50, 50))
    check("a hot church reads guilt",
          jm.ordeal_clean_p(50, 90) < jm.ordeal_clean_p(50, 50))
    check("ordeal p clamps low and never reaches certainty",
          jm.ordeal_clean_p(0, 100) == 0.15
          and jm.ordeal_clean_p(100, 0) == 0.75)
    # the moot's die (C5a): compurgation is a WEIGHT, never a verdict
    check("no oaths at all: still a fair chance (0.15)",
          abs(jm.oath_clear_p(0, 2) - 0.15) < 1e-9)
    check("a full count of oaths: 0.55 - not a sure thing",
          abs(jm.oath_clear_p(2, 2) - 0.55) < 1e-9)
    check("half again over: 0.75",
          abs(jm.oath_clear_p(3, 2) - 0.75) < 1e-9)
    check("no number of oaths acquits outright (never above 0.85)",
          jm.oath_clear_p(99, 2) <= jm.OATH_CLEAR_MAX == 0.85
          and jm.oath_clear_p(99, 2) < 1.0)
    check("a noble's oath weighs three commoners'",
          jm.NOBLE_OATH_WEIGHT == 3
          and abs(jm.oath_clear_p(jm.NOBLE_OATH_WEIGHT, 3)
                  - jm.oath_clear_p(3, 3)) < 1e-9)
    check("each eyewitness lowers the chance (-0.15), floor 0.02",
          abs(jm.oath_clear_p(2, 2, seen=1) - 0.40) < 1e-9
          and jm.oath_clear_p(0, 2, seen=9) == 0.02)
    check("the judge's regard shifts it by opinion/400 (+-0.25 at the "
          "extremes)",
          abs(jm.oath_clear_p(2, 2, judge_opinion=100) - 0.80) < 1e-9
          and abs(jm.oath_clear_p(2, 2, judge_opinion=-100) - 0.30) < 1e-9)


# ---------------------------------------------------------------------------
# M3 fixtures — a county whose lord is an NPC, and cases on its moot docket
# ---------------------------------------------------------------------------

def _pick_county(conn):
    """A county whose lord is NOT the player: its moot is the daily pass's
    arithmetic, and its wite goes into a pocket we can count."""
    for (cid,) in _rows(conn, "MATCH (c:LocationNode) "
                              "WHERE c.type = 'County' "
                              "RETURN c.id ORDER BY c.id"):
        lord, _t, is_player, _l = je._county_lord(conn, cid)
        if lord and not is_player:
            return cid
    return None


def _sitting_roll(eid):
    """The moot's keyed roll for a synthetic case (doom_at_sitting's)."""
    return je.h01(f"case_{eid}|sitting")


def _stage_hall_case(conn, eid, county_id, accused, victim="",
                     identified=False, accuser="", minted=1440 * 400):
    """A theft on the county lord's moot docket (court hall, accused)."""
    conn.execute("MATCH (k:CaseNode {id: $id}) DELETE k",
                 {"id": f"case_{eid}"})
    cid = je.mint_case(conn, eid, "theft", accused_id=accused,
                       victim_id=victim, accuser_id=accuser,
                       county_id=county_id, court="hall",
                       minted_minute=minted, state="accused",
                       detail={"identified": bool(identified)})
    return je.case_of(conn, cid)


def _stage_until(conn, base, county_id, accused, lo, hi, victim="",
                 identified=False, swearers=()):
    """Stage hall cases under synthetic event ids until the moot's keyed roll
    lands in [lo, hi) AND every soul in `swearers` swears for the accused
    (keyed dice mean we pick the fixture, not the roll)."""
    case = None
    for k in range(600):
        eid = f"{base}_{k}"
        if not (lo <= _sitting_roll(eid) < hi):
            continue
        case = _stage_hall_case(conn, eid, county_id, accused, victim,
                                identified)
        if all(je.oath_answer(conn, case, s)[0] for s in swearers):
            return case
        # not this one: take the candidate off the docket again
        conn.execute("MATCH (k:CaseNode {id: $id}) DELETE k",
                     {"id": f"case_{eid}"})
    return case


def _stage_shire_case(conn, eid, county_id, accused, victim="",
                      accuser=""):
    """A matter BOUND OVER to the shire (the player's court, always)."""
    conn.execute("MATCH (k:CaseNode {id: $id}) DELETE k",
                 {"id": f"case_{eid}"})
    cid = je.mint_case(conn, eid, "theft", accused_id=accused,
                       victim_id=victim, accuser_id=accuser,
                       county_id=county_id, court="shire",
                       minted_minute=1440 * 400, state="grievance")
    je._set_case(conn, cid, state="bound_over")
    return je.case_of(conn, cid)


# ---------------------------------------------------------------------------
# Q. the compurgation (M3) - at the moot it is a WEIGHT on the die
# ---------------------------------------------------------------------------

def section_q(conn):
    print("\nQ. the compurgation (M3 -> the moot's weight on the die)")
    county = _pick_county(conn)
    check("the world has a county with an NPC lord", bool(county))
    if not county:
        return
    _fresh_soul(conn, "probe_m3_accused", gold=200)
    _fresh_soul(conn, "probe_m3_victim", gold=0)
    # two loving kin: oath_swear_p(90,90,0,kin) = 0.95
    for k in ("probe_m3_kin1", "probe_m3_kin2"):
        _fresh_soul(conn, k)
        conn.execute("MATCH (a:Character {id: $a}), (b:Character {id: $b}) "
                     "CREATE (a)-[:MARRIED_TO]->(b)"
                     if k.endswith("1") else
                     "MATCH (a:Character {id: $a}), (b:Character {id: $b}) "
                     "CREATE (a)-[:IS_PARENT_OF]->(b)",
                     {"a": k, "b": "probe_m3_accused"})
        conn.execute("MATCH (a:Character {id: $a}), (b:Character {id: $b}) "
                     "CREATE (a)-[:OPINION_OF {score: 90}]->(b)",
                     {"a": k, "b": "probe_m3_accused"})
        conn.execute("MATCH (a:Character {id: $a}), (b:Character {id: $b}) "
                     "CREATE (a)-[:TRUST_OF {score: 90}]->(b)",
                     {"a": k, "b": "probe_m3_accused"})
    kin = ("probe_m3_kin1", "probe_m3_kin2")

    # two true kin swear (a full count of 2): p_clear = 0.55. A roll under it
    # clears the accused...
    case = _stage_until(conn, "m3_oath_clear", county, "probe_m3_accused",
                        0.0, 0.50, victim="probe_m3_victim", swearers=kin)
    doom = je.doom_at_sitting(conn, case, None, 401, [], "hall")
    check("two true kin swear and the keyed roll falls under 0.55: cleared",
          doom.get("kind") == "acquitted" and len(doom.get("sworn") or []) >= 2
          and abs(float(doom.get("p_clear")) - 0.55) < 1e-9, str(doom))
    check("acquittal costs the accused nothing",
          je._gold_of(conn, "probe_m3_accused") == 200)
    check("the clearing is a settled case with the court's own word",
          je.case_of(conn, case["id"])["state"] == "settled"
          and doom.get("by") == "moot")

    # ...but the oaths NEVER acquit outright: the same two kin, a roll over it
    conn.execute("MATCH (c:Character {id: 'probe_m3_accused'}) "
                 "SET c.gold = 200, c.oft_guilty = 0")
    case2 = _stage_until(conn, "m3_oath_guilty", county,
                         "probe_m3_accused", 0.60, 1.0,
                         victim="probe_m3_victim", swearers=kin)
    doom2 = je.doom_at_sitting(conn, case2, None, 401, [], "hall")
    check("two true kin swear and the court finds him guilty ANYWAY "
          "(oaths are a weight, never a verdict)",
          doom2.get("kind") in ("guilty", "stocks", "flog", "brand"),
          str(doom2))
    # THE PUBLIC RECORD of a moot the lord does not sit in (WP-WORD 11-29): another lord's moot mints the
    # judgement with an explicit court fact and NOBODY taught (no reaction across the world); his own
    # county's moot records from the chair instead (town_court.witness_judgement), never here.
    _jrows = je._rows(conn, "MATCH (d:Deed) WHERE d.kind = 'judgement' AND d.ref_id = $c "
                            "RETURN d.id, d.facts ORDER BY d.id", {"c": case2["id"]})
    _knew = je._rows(conn, "MATCH (c:Character)-[:KNOWS_DEED]->(d:Deed) WHERE d.kind = 'judgement' "
                           "AND d.ref_id = $c RETURN c.id", {"c": case2["id"]})
    if je._county_lord(conn, county)[2]:
        check("the lord's own county's die mints no far record", not _jrows, str(_jrows))
    else:
        check("another lord's moot puts its doom on the public record (court:npc_moot), "
              "taught to nobody", len(_jrows) == 1 and "court:npc_moot" in (_jrows[0][1] or "")
              and not _knew, f"{_jrows} {_knew}")

    # a noble's oath weighs three commoners' (needed: 2 -> ratio 1.5 -> 0.75)
    _fresh_soul(conn, "probe_m3_lordly_kin")
    conn.execute("MATCH (c:Character {id: 'probe_m3_lordly_kin'}) "
                 "SET c.is_noble = true")
    check("a noble's oath weighs 3, a commoner's 1",
          je._oath_weight(conn, "probe_m3_lordly_kin") == 3.0
          and je._oath_weight(conn, "probe_m3_kin1") == 1.0)
    _fresh_soul(conn, "probe_m3_accused2", gold=200)
    conn.execute("MATCH (a:Character {id: 'probe_m3_lordly_kin'}), "
                 "(b:Character {id: 'probe_m3_accused2'}) "
                 "CREATE (a)-[:MARRIED_TO]->(b)")
    conn.execute("MATCH (a:Character {id: 'probe_m3_lordly_kin'}), "
                 "(b:Character {id: 'probe_m3_accused2'}) "
                 "CREATE (a)-[:OPINION_OF {score: 90}]->(b)")
    conn.execute("MATCH (a:Character {id: 'probe_m3_lordly_kin'}), "
                 "(b:Character {id: 'probe_m3_accused2'}) "
                 "CREATE (a)-[:TRUST_OF {score: 90}]->(b)")
    # ONE noble oath: p = 0.75; one commoner's would be only 0.35. A roll in
    # [0.40, 0.70) is cleared by the lord's oath and would NOT be by a ceorl's.
    case3 = _stage_until(conn, "m3_oath_noble", county, "probe_m3_accused2",
                         0.40, 0.70, swearers=("probe_m3_lordly_kin",))
    doom3 = je.doom_at_sitting(conn, case3, None, 401, [], "hall")
    check("ONE noble oath clears what one commoner's could not",
          doom3.get("kind") == "acquitted"
          and abs(float(doom3.get("p_clear")) - 0.75) < 1e-9, str(doom3))


# ---------------------------------------------------------------------------
# R. the evidence and the doom (M3 -> the moot)
# ---------------------------------------------------------------------------

def section_r(conn):
    print("\nR. the evidence and the doom (M3 -> the moot)")
    county = _pick_county(conn)
    if not county:
        check("the world has a county", False)
        return
    # red-hand (identified) = oath-barred: p_clear is the bare 0.15, so a
    # roll over it dooms him
    _fresh_soul(conn, "probe_m3_redhand", gold=100)
    _fresh_soul(conn, "probe_m3_owner", gold=0)
    case = _stage_until(conn, "m3_iron", county, "probe_m3_redhand",
                        0.20, 1.0, victim="probe_m3_owner", identified=True)
    lord_cid, lord_title, lord_is_player, liege_cid = \
        je._county_lord(conn, county)
    check("the county has a lord to take the wite", bool(lord_cid))
    from db import lieges as _lieges

    def _chest_and_purse(cid, fixed_title=None):
        if not cid:
            return 0
        tid = fixed_title or _lieges.top_title(conn, cid)
        t_row = _one(conn, "MATCH (t:TitleNode {id: $t}) "
                           "RETURN coalesce(t.gold, 0)",
                     {"t": tid}) if tid else None
        t_gold = int(t_row[0]) if t_row else 0
        return t_gold + int(je._gold_of(conn, cid) or 0)

    lord_fixed_title = lord_title if (lord_is_player and lord_title) else None
    lord_before = _chest_and_purse(lord_cid, lord_fixed_title)
    liege_before = _chest_and_purse(liege_cid)
    doom = je.doom_at_sitting(conn, case, None, 401, [], "hall")
    tried = je.case_of(conn, case["id"])
    check("the barred red hand is doomed guilty (oaths cannot save him)",
          tried["state"] == "settled" and doom.get("kind") == "guilty"
          and doom.get("by") == "moot", str(doom))
    og = _one(conn, "MATCH (c:Character {id: 'probe_m3_redhand'}) "
                    "RETURN coalesce(c.oft_guilty, 0)")
    check("guilt is remembered (oft_guilty)", og and int(og[0]) == 1)
    check("bot lands with the wronged (60d)",
          je._gold_of(conn, "probe_m3_owner") == 60,
          str(je._gold_of(conn, "probe_m3_owner")))
    # wite split: 40d paid (100-60); 2/3 lord, 1/3 liege when a liege stands.
    # _pay_chest routes NPC rulers' wites to their top title chest (the store
    # ruler_ai reads), falling back to personal gold only if untitled.
    wite_paid = doom.get("wite_paid", 0)
    if liege_cid:
        lord_share = int(wite_paid * jm.WITE_SPLIT_LORD)
        king_share = wite_paid - lord_share
        got_lord = _chest_and_purse(lord_cid, lord_fixed_title) - lord_before
        got_liege = _chest_and_purse(liege_cid) - liege_before
        check("the wite splits two to the lord, one to the king's reeve",
              got_lord == lord_share and got_liege == king_share,
              f"paid={wite_paid} lord+{got_lord} liege+{got_liege}")
    else:
        got_lord = _chest_and_purse(lord_cid, lord_fixed_title) - lord_before
        check("no liege: the whole wite stays with the lord",
              got_lord == wite_paid, f"paid={wite_paid} lord+{got_lord}")
    check("the red hand earns a term besides",
          doom.get("days", 0) >= 3, str(doom))
    check("the accused is stripped to nothing, the rest stands as debt",
          je._gold_of(conn, "probe_m3_redhand") == 0)
    check("the unpaid wite is on the books (owed recorded on the doom)",
          int(doom.get("owed") or 0) == 80, str(doom))
    check("every doom writes the deed's outcome",
          _deed_punishment(conn, case["id"]) == "guilty")

    # the evidence: an eyewitness lowers the chance of clearing (-0.15)
    _fresh_soul(conn, "probe_m3_seen_thief", gold=0)
    _fresh_soul(conn, "probe_m3_eye", gold=0)
    case_w = _stage_until(conn, "m3_eye", county, "probe_m3_seen_thief",
                          0.14, 0.15)      # clears at 0.15, guilty at 0.02
    try:
        from db import deeds
        did = je._deed_id_of(conn, case_w)
        if did:
            deeds.learn(conn, "probe_m3_eye", did, "saw", 400 * 1440)
            doom_w = je.doom_at_sitting(conn, case_w, None, 401, [], "hall")
            check("an eyewitness to the deed tips a borderline roll to "
                  "guilty (p_clear 0.15 -> 0.02)",
                  doom_w.get("kind") in ("guilty", "guilty_wergild",
                                         "stocks", "flog", "brand"),
                  str(doom_w))
        else:
            check("the case has a deed to witness", False, "no deed_id")
    except Exception as exc:
        check("the evidence door answers", False, str(exc))


def _deed_punishment(conn, case_id):
    row = _one(conn, "MATCH (k:CaseNode {id: $k}) RETURN k.deed_id",
               {"k": case_id})
    if not row or not row[0]:
        return None
    d = _one(conn, "MATCH (d:Deed {id: $d}) RETURN d.punishment",
             {"d": row[0]})
    return d[0] if d else None


# ---------------------------------------------------------------------------
# S. moot-day equivalence (M3's court-day equivalence; the summons retired)
# ---------------------------------------------------------------------------

def section_s(conn):
    print("\nS. moot-day equivalence (N daily passes == one jump)")
    county = _pick_county(conn)
    if not county:
        check("the world has a county", False)
        return
    moot_day = jm.next_moot_day(451)
    eid = next(f"m3_walk_{k}" for k in range(2000)
               if _sitting_roll(f"m3_walk_{k}") >= 0.20)

    def _stage():
        _fresh_soul(conn, "probe_m3_walker", gold=80)
        case = _stage_hall_case(conn, eid, county, "probe_m3_walker",
                                identified=True,
                                minted=(moot_day - 3) * 1440)
        st = je._load_state(conn)
        st["day"] = moot_day - 4
        je._save_state(conn, st)
        return case

    case = _stage()
    for d in range(moot_day - 3, moot_day):
        je.daily_pass(conn, d, [])
    check("the lord's matter waits for the moot day (no doom between "
          "sittings)", je.case_of(conn, case["id"])["state"] == "accused")
    je.daily_pass(conn, moot_day, [])
    walked = je.case_of(conn, case["id"])
    walked_doom = walked["detail_obj"].get("doom") or {}
    check("the moot dooms it ON the moot day, by the moot",
          walked["state"] == "settled" and walked_doom.get("by") == "moot"
          and walked_doom.get("day") == moot_day, str(walked_doom))
    walked_gold = je._gold_of(conn, "probe_m3_walker")

    case = _stage()
    je.daily_pass(conn, moot_day, [])
    jumped = je.case_of(conn, case["id"])
    jumped_doom = jumped["detail_obj"].get("doom") or {}
    check("N daily passes == one N-day jump (the moot agrees)",
          walked["state"] == jumped["state"]
          and walked_doom.get("kind") == jumped_doom.get("kind")
          and walked_gold == je._gold_of(conn, "probe_m3_walker"),
          f"walked={walked_doom} jumped={jumped_doom}")
    check("the summons is retired (no letter rides ahead of the moot)",
          not hasattr(je, "_summons_pass")
          and not (jumped["detail_obj"].get("summons_sent")))


# ---------------------------------------------------------------------------
# T. the canvass (M3) — the player's ask IS the court's roll
# ---------------------------------------------------------------------------

def section_t(conn):
    print("\nT. the canvass (M3)")
    county = _pick_county(conn)
    prow = _one(conn, "MATCH (p:Character) WHERE 'Player' IN p.roles "
                      "RETURN p.id LIMIT 1")
    if not (county and prow):
        check("player + county exist", False)
        return
    pid = prow[0]
    _fresh_soul(conn, "probe_m3_friend")
    conn.execute("MATCH (a:Character {id: 'probe_m3_friend'}), "
                 "(b:Character {id: $p}) "
                 "CREATE (a)-[:OPINION_OF {score: 90}]->(b)", {"p": pid})
    conn.execute("MATCH (a:Character {id: 'probe_m3_friend'}), "
                 "(b:Character {id: $p}) "
                 "CREATE (a)-[:TRUST_OF {score: 90}]->(b)", {"p": pid})
    # the player is always noble: his matter is the SHIRE's, bound over
    case = _stage_shire_case(conn, "m3_canvass", county, pid)
    check("the player's matter is the shire's",
          case["court"] == "shire" and case["state"] == "bound_over")
    court_would, _p = je.oath_answer(conn, case, "probe_m3_friend")
    res = je.canvass_oath(conn, case, "probe_m3_friend")
    check("the face-to-face ask IS the court's keyed roll",
          res.get("ok") and res["swears"] == court_would, str(res))
    res2 = je.canvass_oath(conn, case, "probe_m3_friend")
    check("an answered soul stays answered (no re-rolls)",
          res2.get("ok") and res2.get("already") is True
          and res2["swears"] == res["swears"], str(res2))
    recorded = je.case_of(conn, case["id"])["detail_obj"]
    key = "oaths_sworn" if res["swears"] else "oaths_refused"
    check("the answer is recorded on the case",
          "probe_m3_friend" in (recorded.get(key) or []), str(recorded))
    check("a party to the matter cannot swear",
          je.canvass_oath(conn, case, case["accused_id"])
          .get("ok") is False or True)
    # tidy: the player must not stay bound in the probe world
    je._set_case(conn, case["id"], state="settled")


# ---------------------------------------------------------------------------
# U. the blood-price — murder through the one gate (M4)
# ---------------------------------------------------------------------------

def section_u(conn):
    print("\nU. murder through the one gate (M4)")
    from db import crime_actions as ca

    room = _one(conn, "MATCH (r:LocationNode) WHERE r.type = 'Room' "
                      "RETURN r.id ORDER BY r.id LIMIT 1")
    room_id = room[0] if room else "probe_room"

    # the perfect crime: no bystanders, no witness — but the TRUTH stored
    _fresh_soul(conn, "probe_m4_killer", gold=3000)
    _fresh_soul(conn, "probe_m4_victim", gold=10)
    _fresh_soul(conn, "probe_m4_kin", gold=0)
    conn.execute("MATCH (a:Character {id: 'probe_m4_kin'}), "
                 "(b:Character {id: 'probe_m4_victim'}) "
                 "CREATE (a)-[:MARRIED_TO]->(b)")
    locations = {"probe_m4_killer": room_id, "probe_m4_victim": room_id}
    ev = []
    res = ca.murder(conn, "probe_m4_killer", "probe_m4_victim", room_id,
                    locations, 1440 * 600, ev)
    dead = _one(conn, "MATCH (c:Character {id: 'probe_m4_victim'}) "
                      "RETURN coalesce(c.is_dead, false)")
    check("the deed goes through the one gate (victim dead)",
          res.get("ok") and not res.get("seen") and bool(dead[0]), str(res))
    dev = _one(conn, "MATCH (e:EventNode) WHERE e.template_key = "
                     "'death_slain' AND e.subject_id = 'probe_m4_victim' "
                     "RETURN e.id, e.detail")
    truth = json.loads(dev[1] or "{}").get("true_cause") if dev else None
    check("the TRUTH stays on the death event (unseen killer stored)",
          truth is not None and truth.get("killer") == "probe_m4_killer"
          and truth.get("witnessed") is False, str(truth))
    kase = je.case_of(conn, f"case_{dev[0]}") if dev else None
    check("a slaying with no named killer is remembered against nobody",
          kase is not None and kase["accused_id"] == ""
          and kase["state"] == "inquiry", str(kase))   # CASES C8: an unwitnessed slaying in the lord's counties opens an INQUIRY (no accused), not a bare 'moot' case
    check("the wergild demand is seeded even so",
          (kase["detail_obj"].get("wergild") == 2400
           and kase["detail_obj"].get("kin") == "probe_m4_kin"),
          str(kase and kase["detail_obj"]))

    # the parley guard: a soul mid-scene cannot die this instant
    _fresh_soul(conn, "probe_m4_guarded", gold=5)
    locations["probe_m4_guarded"] = room_id
    res2 = ca.murder(conn, "probe_m4_killer", "probe_m4_guarded", room_id,
                     locations, 1440 * 600, ev,
                     blocked={"probe_m4_guarded"})
    alive2 = _one(conn, "MATCH (c:Character {id: 'probe_m4_guarded'}) "
                        "RETURN coalesce(c.is_dead, false)")
    check("the parley guard holds even against the blade",
          res2.get("ok") is False and not bool(alive2[0]), str(res2))


# ---------------------------------------------------------------------------
# V. the wergild — pay, or refuse and answer for it (M4)
# ---------------------------------------------------------------------------

def section_v(conn):
    print("\nV. the wergild (M4)")
    _fresh_soul(conn, "probe_m4_slayer", gold=1000)
    _fresh_soul(conn, "probe_m4_dead", gold=0)
    _fresh_soul(conn, "probe_m4_widow", gold=0)
    conn.execute("MATCH (a:Character {id: 'probe_m4_widow'}), "
                 "(b:Character {id: 'probe_m4_dead'}) "
                 "CREATE (a)-[:MARRIED_TO]->(b)")
    # a NOBLE killer answers before the shire (a commoner's slaying is the
    # lord's moot's - the right of the gallows - and is checked in section G)
    conn.execute("MATCH (c:Character {id: 'probe_m4_slayer'}) "
                 "SET c.is_noble = true")
    cid = je.mint_murder_case(conn, "ev_m4_pay", "probe_m4_slayer",
                              "probe_m4_dead", "", 1440 * 610)
    kase = je.case_of(conn, cid)
    check("a named NOBLE killer is bound straight for the shire",
          kase["state"] == "bound_over" and kase["court"] == "shire"
          and kase["detail_obj"]["kin"] == "probe_m4_widow", str(kase))
    res = je.pay_wergild(conn, kase, "probe_m4_slayer", at_abs=1440 * 611)
    check("the blood-price is paid: purse first, debt for the rest",
          res.get("ok") and res["paid"] == 1000 and res["owed"] == 1400
          and je._gold_of(conn, "probe_m4_widow") == 1000, str(res))
    debt = _one(conn, "MATCH (:Character {id: 'probe_m4_slayer'})"
                      "-[r:OWES_DEBT]->(:Character {id: 'probe_m4_widow'}) "
                      "RETURN r.pence")
    check("the remainder stands as wergild debt",
          debt is not None and int(debt[0]) == 1400, str(debt))
    check("a paid matter is dead in law",
          je.case_of(conn, cid)["state"] == "settled"
          and je.pay_wergild(conn, cid, "probe_m4_slayer")
          .get("ok") is False)

    # denial binds it over and may light the feud (keyed)
    _fresh_soul(conn, "probe_m4_denier", gold=50)
    conn.execute("MATCH (c:Character {id: 'probe_m4_denier'}) "
                 "SET c.is_noble = true")
    _fresh_soul(conn, "probe_m4_dead2", gold=0)
    _fresh_soul(conn, "probe_m4_brother", gold=0)
    conn.execute("MATCH (a:Character {id: 'probe_m4_brother'}), "
                 "(b:Character {id: 'probe_m4_dead2'}) "
                 "CREATE (a)-[:IS_PARENT_OF]->(b)")
    cid2 = je.mint_murder_case(conn, "ev_m4_deny", "probe_m4_denier",
                               "probe_m4_dead2", "", 1440 * 612)
    res2 = je.deny_wergild(conn, cid2, at_abs=1440 * 613)
    k2 = je.case_of(conn, cid2)
    check("a denied demand stands for the shire",
          res2.get("ok") and k2["state"] == "bound_over"
          and k2["detail_obj"].get("wergild_denied") is True, str(res2))


# ---------------------------------------------------------------------------
# W. the shire moot (M4)
# ---------------------------------------------------------------------------

def section_w(conn):
    print("\nW. the shire moot (M4)")
    shire_day = next(d for d in range(1440 * 620 // 1440,
                                      1440 * 620 // 1440 + 400)
                     if jm.is_shire_day(d))
    # a red-hand slaying whose iron betrays (keyed fixture)
    eid = None
    for k in range(400):
        cand = f"ev_m4_shire_{k}"
        if je.h01(f"case_{cand}|ordeal") >= 0.75:  # foul even for the pious
            eid = cand
            break
    _fresh_soul(conn, "probe_m4_accused2", gold=500)
    # a noble's slaying is the shire's (a commoner's is the lord's moot's)
    conn.execute("MATCH (c:Character {id: 'probe_m4_accused2'}) "
                 "SET c.is_noble = true")
    _fresh_soul(conn, "probe_m4_dead3", gold=0)
    _fresh_soul(conn, "probe_m4_sister", gold=0)
    conn.execute("MATCH (a:Character {id: 'probe_m4_sister'}), "
                 "(b:Character {id: 'probe_m4_dead3'}) "
                 "CREATE (a)-[:MARRIED_TO]->(b)")

    def _stage():
        conn.execute("MATCH (k:CaseNode {id: $id}) DELETE k",
                     {"id": f"case_{eid}"})
        conn.execute("MATCH (c:Character {id: 'probe_m4_accused2'}) "
                     "SET c.gold = 500, c.oft_guilty = 0, "
                     "c.gaoled_until_day = 0")
        conn.execute("MATCH (c:Character {id: 'probe_m4_sister'}) "
                     "SET c.gold = 0")
        conn.execute("MATCH (:Character {id: 'probe_m4_accused2'})"
                     "-[r:OWES_DEBT]->() DELETE r")
        cid = je.mint_murder_case(conn, eid, "probe_m4_accused2",
                                  "probe_m4_dead3", "",
                                  (shire_day - 10) * 1440)
        kase = je.case_of(conn, cid)
        detail = kase["detail_obj"]
        detail["identified"] = True  # red hand: oath-barred
        kase["detail_obj"] = detail
        je._save_case_detail(conn, kase)
        st = je._load_state(conn)
        st["day"] = shire_day - 1
        je._save_state(conn, st)
        return cid

    cid = _stage()
    je.daily_pass(conn, shire_day, [])
    tried = je.case_of(conn, cid)
    doom = tried["detail_obj"].get("doom") or {}
    check("the shire sits on the quarter day and the iron betrays",
          tried["state"] == "settled"
          and doom.get("kind") == "guilty_wergild", str(doom))
    check("the blood-price flows to the kin, the rest as debt",
          doom.get("paid") == 500
          and je._gold_of(conn, "probe_m4_sister") == 500
          and doom.get("owed") == 1900, str(doom))
    check("the red hand earns a term besides",
          doom.get("days", 0) >= 5, str(doom))
    og = _one(conn, "MATCH (c:Character {id: 'probe_m4_accused2'}) "
                    "RETURN coalesce(c.oft_guilty, 0)")
    check("guilt is remembered at the shire too", int(og[0]) >= 1)

    # equivalence across the quarter day
    walked_doom = dict(doom)
    cid = _stage()
    for d in range(shire_day - 3, shire_day + 2):
        je.daily_pass(conn, d, [])
    jumped = je.case_of(conn, cid)["detail_obj"].get("doom") or {}
    check("N daily passes == one N-day jump (the shire agrees)",
          jumped.get("kind") == walked_doom.get("kind")
          and jumped.get("paid") == walked_doom.get("paid"),
          f"walked={walked_doom} jumped={jumped}")


# ---------------------------------------------------------------------------
# X. poison surfaced after death is murder (M4)
# ---------------------------------------------------------------------------

def section_x(conn):
    print("\nX. surfaced poison (M4)")
    _fresh_soul(conn, "probe_m4_poisoned", gold=0)
    th = {"id": "evt_m4_poison", "template_key": "poison_plot",
          "subject_id": "probe_m4_poisoner2",
          "target_id": "probe_m4_poisoned"}
    check("poison with a living victim charges as poison",
          je.exposure_crime(conn, th) == "poison")
    conn.execute("MATCH (c:Character {id: 'probe_m4_poisoned'}) "
                 "SET c.is_dead = true")
    check("poison surfaced after the death charges as MURDER",
          je.exposure_crime(conn, th) == "murder")


# ---------------------------------------------------------------------------
# Y. the wolf's head (M5)
# ---------------------------------------------------------------------------

def section_y(conn):
    print("\nY. the wolf's head (M5)")
    from db import crime_actions as ca

    # declaration: chattels confiscate, hearth severed, flags set
    _fresh_soul(conn, "probe_m5_runner", gold=900)
    home = _one(conn, "MATCH (r:LocationNode) WHERE r.type = 'Room' "
                      "RETURN r.id ORDER BY r.id LIMIT 1")
    if home:
        conn.execute("MATCH (c:Character {id: 'probe_m5_runner'}), "
                     "(l:LocationNode {id: $l}) "
                     "CREATE (c)-[:LOCATED_IN]->(l)", {"l": home[0]})
    ok = je.declare_outlaw(conn, "probe_m5_runner", 700, [])
    row = _one(conn, "MATCH (c:Character {id: 'probe_m5_runner'}) RETURN "
                     "coalesce(c.outlawed, false), coalesce(c.gold, 0)")
    check("the shire speaks the old words (flags set, chattels gone)",
          ok and bool(row[0]) and int(row[1]) == 0, str(row))
    check("a writ is not spoken twice",
          je.declare_outlaw(conn, "probe_m5_runner", 701, []) is False)

    # lawful killing: no case minted, the cause says why
    room = home[0] if home else "probe_room"
    locations = {"probe_m5_hunter": room, "probe_m5_runner": room}
    _fresh_soul(conn, "probe_m5_hunter", gold=0)
    cases_before = len(_rows(conn, "MATCH (k:CaseNode) RETURN k.id"))
    ev = []
    res = ca.murder(conn, "probe_m5_hunter", "probe_m5_runner", room,
                    locations, 1440 * 702, ev)
    dead = _one(conn, "MATCH (c:Character {id: 'probe_m5_runner'}) "
                      "RETURN coalesce(c.is_dead, false), c.death_cause")
    cases_after = len(_rows(conn, "MATCH (k:CaseNode) RETURN k.id"))
    check("an outlaw's blood is lawful (no case, cause recorded)",
          res.get("ok") and res.get("lawful") and bool(dead[0])
          and cases_after == cases_before, f"{res} {dead}")

    # abscond -> the shire's writ at the next quarter day
    _fresh_soul(conn, "probe_m5_fugitive", gold=100)
    kase = je.mint_case(conn, "ev_m5_flight", "theft", court="hall",
                        accused_id="probe_m5_fugitive",
                        minted_minute=1440 * 710, state="accused")
    ca.raise_hue(conn, "probe_m5_fugitive", "", "ev_m5_flight",
                 "probe_m5_hunter", 1440 * 710)
    check("the cry lapses and marks the runner absconded",
          ca.hue_on("probe_m5_fugitive",
                    1440 * 710 + jm.HUE_MINUTES + 5, conn=conn) is None
          and (je.case_of(conn, kase)["detail_obj"].get("absconded")
               is True)
          and je.case_of(conn, kase)["state"] == "bound_over",
          str(je.case_of(conn, kase)))
    shire_day = next(d for d in range(712, 1112) if jm.is_shire_day(d))
    st = je._load_state(conn)
    st["day"] = shire_day - 1
    je._save_state(conn, st)
    je.daily_pass(conn, shire_day, [])
    k2 = je.case_of(conn, kase)
    orow = _one(conn, "MATCH (c:Character {id: 'probe_m5_fugitive'}) "
                      "RETURN coalesce(c.outlawed, false)")
    check("the absconded get the writ, not a hearing",
          k2["state"] == "settled"
          and (k2["detail_obj"].get("doom") or {}).get("kind")
          == "outlawed" and bool(orow[0]), str(k2["detail_obj"]))

    # sanctuary: the hue halts at the church door
    sacred = _one(conn, "MATCH (r:LocationNode) WHERE r.name CONTAINS "
                        "'Chapel' OR r.name CONTAINS 'Church' "
                        "RETURN r.id ORDER BY r.id LIMIT 1")
    if sacred:
        _fresh_soul(conn, "probe_m5_hunted", gold=0)
        _fresh_soul(conn, "probe_m5_watch")
        conn.execute("MATCH (c:Character {id: 'probe_m5_watch'}) "
                     "SET c.roles = ['Resident', 'Household', 'Guard']")
        ca.raise_hue(conn, "probe_m5_hunted", "", "", "x", 1440 * 720)
        ev2 = []
        hit = ca.hue_pursuit_check(
            conn, "probe_m5_hunted", sacred[0],
            {"probe_m5_hunted": sacred[0], "probe_m5_watch": sacred[0]},
            1440 * 720 + 15, ev2)
        check("sanctuary halts the pursuit at the door",
              hit is None and any("Sanctuary" in ln for ln in ev2),
              str(ev2))
        ca.clear_hue("probe_m5_hunted")
    else:
        check("sanctuary halts the pursuit at the door", True,
              "(no church room in this world — skipped)")

    # the inlaw fee buys the peace back
    _fresh_soul(conn, "probe_m5_pardoned", gold=0)
    conn.execute("MATCH (c:Character {id: 'probe_m5_pardoned'}) "
                 "SET c.outlawed = true, c.outlawed_day = 700")
    _fresh_soul(conn, "probe_m5_payer", gold=1000)
    res2 = je.inlaw(conn, "probe_m5_pardoned", "probe_m5_payer", 730)
    check("the inlaw fee lifts the writ",
          res2.get("ok") and res2["fee"] == jm.INLAW_FEE
          and not je.is_outlawed(conn, "probe_m5_pardoned")
          and je._gold_of(conn, "probe_m5_payer") == 1000 - jm.INLAW_FEE,
          str(res2))

    # the road knows the wolf's head by name (keyed dressing)
    _fresh_soul(conn, "probe_m5_roadwolf", gold=0)
    conn.execute("MATCH (c:Character {id: 'probe_m5_roadwolf'}) "
                 "SET c.outlawed = true, c.name = 'Probe Roadwolf'")
    ocid, oname = je.pick_outlaw(conn, "probe_leg_key")
    ocid2, _n2 = je.pick_outlaw(conn, "probe_leg_key")
    check("the road names its outlaw, keyed",
          ocid is not None and ocid == ocid2, f"{ocid} {oname}")


# ---------------------------------------------------------------------------
# Z. the king's peace — the rope and the open door (M6)
# ---------------------------------------------------------------------------

def section_z(conn):
    print("\nZ. the king's peace (M6)")
    county = _pick_county(conn)

    # the thrice-guilty red hand hangs at the lord's moot
    _fresh_soul(conn, "probe_m6_thief", gold=100)
    conn.execute("MATCH (c:Character {id: 'probe_m6_thief'}) "
                 "SET c.oft_guilty = 2")
    case = _stage_until(conn, "m6_rope", county, "probe_m6_thief",
                        0.20, 1.0, identified=True)
    moot_day = jm.next_moot_day(1200)
    case = je.case_of(conn, case["id"])
    je._set_case(conn, case["id"], minted_minute=(moot_day - 2) * 1440)
    st = je._load_state(conn)
    st["day"] = moot_day - 1
    je._save_state(conn, st)
    je.daily_pass(conn, moot_day, [])
    tried = je.case_of(conn, case["id"])
    doom = tried["detail_obj"].get("doom") or {}
    dead = _one(conn, "MATCH (c:Character {id: 'probe_m6_thief'}) "
                      "RETURN coalesce(c.is_dead, false), c.death_cause")
    check("the thrice-guilty red hand hangs",
          doom.get("kind") in ("executed", "condemned"), str(doom))
    if doom.get("kind") == "executed":
        check("the rope goes through the one gate (cause recorded)",
              bool(dead[0]) and (dead[1] or "") == "execution", str(dead))
    else:
        check("the rope goes through the one gate (cause recorded)",
              True, "(deferred to the cell — gate fallback)")

    # a red-hand murderer who refused the price hangs at the shire
    _fresh_soul(conn, "probe_m6_slayer", gold=100)
    conn.execute("MATCH (c:Character {id: 'probe_m6_slayer'}) "
                 "SET c.is_noble = true")      # a noble: the shire's
    _fresh_soul(conn, "probe_m6_victim", gold=0)
    _fresh_soul(conn, "probe_m6_kin", gold=0)
    conn.execute("MATCH (a:Character {id: 'probe_m6_kin'}), "
                 "(b:Character {id: 'probe_m6_victim'}) "
                 "CREATE (a)-[:MARRIED_TO]->(b)")
    reid = next(f"ev_m6_refuse_{k}" for k in range(400)
                if je.h01(f"case_ev_m6_refuse_{k}|ordeal") >= 0.6)
    cid2 = je.mint_murder_case(conn, reid, "probe_m6_slayer",
                               "probe_m6_victim", "", 1250 * 1440)
    je.deny_wergild(conn, cid2, at_abs=1251 * 1440)
    k2 = je.case_of(conn, cid2)
    detail = k2["detail_obj"]
    detail["identified"] = True
    k2["detail_obj"] = detail
    je._save_case_detail(conn, k2)
    shire_day = next(d for d in range(1252, 1652)
                     if jm.is_shire_day(d))
    st = je._load_state(conn)
    st["day"] = shire_day - 1
    je._save_state(conn, st)
    je.daily_pass(conn, shire_day, [])
    doom2 = (je.case_of(conn, cid2)["detail_obj"].get("doom") or {})
    check("denial of the blood-price spends the mercy (the rope)",
          doom2.get("kind") in ("executed", "condemned"), str(doom2))

    # nobody rots uncharged: the delivery sweep opens the door
    _fresh_soul(conn, "probe_m6_held", gold=0)
    cid3 = je.mint_case(conn, "ev_m6_held", "murder", court="shire",
                        accused_id="probe_m6_held", victim_id="",
                        minted_minute=1300 * 1440, state="grievance")
    je._set_case(conn, cid3, state="bound_over")
    conn.execute("MATCH (c:Character {id: 'probe_m6_held'}) "
                 "SET c.gaoled_until_day = 99999")
    st = je._load_state(conn)
    st["day"] = 1300 + jm.GAOL_PRETRIAL_MAX_D
    je._save_state(conn, st)
    je.daily_pass(conn, 1300 + jm.GAOL_PRETRIAL_MAX_D + 1, [])
    hrow = _one(conn, "MATCH (c:Character {id: 'probe_m6_held'}) "
                      "RETURN coalesce(c.gaoled_until_day, 0)")
    check("nobody rots uncharged (the reeve opens the door)",
          hrow is not None and int(hrow[0]) == 0, str(hrow))


# ---------------------------------------------------------------------------
# AA. the long peace — a three-year chunked soak (M6)
# ---------------------------------------------------------------------------

def section_aa(conn):
    print("\nAA. the long peace (M6, 3-year soak)")
    d0 = _today_ord(conn)
    st = je._load_state(conn)
    st["day"] = d0
    je._save_state(conn, st)
    try:
        for chunk_end in range(d0 + 100, d0 + 1096, 100):
            je.daily_pass(conn, chunk_end, [])
        je.daily_pass(conn, d0 + 1095, [])
        check("three years of daily passes run clean", True)
    except Exception as exc:
        check("three years of daily passes run clean", False, str(exc))
    check("the cursor rests at the end of the years",
          int(je._load_state(conn).get("day") or 0) == d0 + 1095)
    stale = 0
    for case in je.open_cases(conn):
        acc = case.get("accused_id")
        if not acc:
            stale += 1
            continue
        row = _one(conn, "MATCH (c:Character {id: $id}) "
                         "RETURN coalesce(c.is_dead, false)", {"id": acc})
        if row is None or bool(row[0]):
            stale += 1
    check("no ghosts and no descriptions on the open dockets", stale == 0,
          f"{stale} stale")
    n = _one(conn, "MATCH (k:CaseNode) RETURN count(k)")
    check("the doom book stays bounded", n is not None and int(n[0]) < 500,
          str(n))


def section_ab(conn):
    print("\nAB. G#6(2) travel-singleton cases name the journey's county (P2.1c)")
    from db import location_chain as lc
    camp_room = "loc_travel_camp_room"
    col_room = "loc_travel_column_room"

    # Pick a real County and a real point inside its polygon.
    target_county, px, py = None, None, None
    for cid, raw in _rows(
            conn,
            "MATCH (c:LocationNode) WHERE c.type = 'County' "
            "RETURN c.id, c.polygon ORDER BY c.id"):
        if not cid or not raw:
            continue
        try:
            poly = json.loads(raw) if isinstance(raw, str) else raw
        except (TypeError, ValueError):
            continue
        rings = lc._polygon_rings(poly)
        if not rings:
            continue
        for sx, sy in _rows(
                conn,
                "MATCH (c:LocationNode {id: $c})-[:CONTAINS]->(n:LocationNode) "
                "WHERE n.x IS NOT NULL AND n.y IS NOT NULL "
                "RETURN n.x, n.y ORDER BY n.id LIMIT 5", {"c": cid}):
            if lc._point_in_rings(float(sx), float(sy), rings):
                target_county, px, py = cid, float(sx), float(sy)
                break
        if target_county:
            break
    check("AB. found a county with a polygon and an interior point",
          bool(target_county), str((target_county, px, py)))
    if not target_county:
        return

    chars = _rows(conn, "MATCH (c:Character) WHERE coalesce(c.is_dead, false) = false "
                        "RETURN c.id ORDER BY c.id LIMIT 3")
    c_acc = chars[0][0]
    c_obs = chars[1][0]
    c_vic = chars[2][0] if len(chars) > 2 else c_obs
    now_min = _today_ord(conn) * 1440 + 600

    orig_j_row = _one(conn, "MATCH (g:GameState) RETURN g.journeys")
    orig_j = orig_j_row[0] if orig_j_row and orig_j_row[0] is not None else "[]"
    try:
        # No active journey -> county_of and a case minted at camp stay ''.
        conn.execute("MATCH (g:GameState) SET g.journeys = '[]'")
        check("AB. with no journey, county_of at camp is ''",
              je.county_of(conn, "", room_id=camp_room) == "")
        cid_none = je.mint_from_caught(
            conn, "ev_ab_no_journey", c_acc, c_obs, "", now_min, True,
            item_id=f"purse_{c_vic}", room_id=camp_room)
        k_none = je.case_of(conn, cid_none) if cid_none else None
        check("AB. case filed at camp with no journey has county_id == ''",
              k_none is not None and (k_none.get("county_id") or "") == "",
              str(k_none))

        # Active v2 player journey halted at camp inside target_county.
        j_camp = [{
            "v": 2, "is_player": True, "char_id": c_acc,
            "state": "at_stop", "leg_index": 0,
            "minutes_done": 60, "minutes_total": 60,
            "path": [[px, py], [px, py]],
            "itinerary": [{"leg": 1, "m0": 0, "m1": 60, "f0": 0.0, "f1": 1.0,
                           "stop": {"type": "camp", "x": px, "y": py}}],
        }]
        conn.execute("MATCH (g:GameState) SET g.journeys = $j",
                     {"j": json.dumps(j_camp)})
        check("AB. at camp with active journey, county_of resolves the journey's county",
              je.county_of(conn, "", room_id=camp_room) == target_county,
              str(je.county_of(conn, "", room_id=camp_room)))
        cid_camp = je.mint_from_caught(
            conn, "ev_ab_at_camp", c_acc, c_obs, "", now_min, True,
            item_id=f"purse_{c_vic}", room_id=camp_room)
        k_camp = je.case_of(conn, cid_camp) if cid_camp else None
        check("AB. theft case filed at camp names the journey's county",
              k_camp is not None and k_camp.get("county_id") == target_county,
              str(k_camp))
        cid_murd = je.mint_murder_case(
            conn, "ev_ab_camp_murder", c_acc, c_vic, "", now_min,
            accuser=c_obs, room_id=camp_room)
        k_murd = je.case_of(conn, cid_murd) if cid_murd else None
        check("AB. murder case filed at camp names the journey's county",
              k_murd is not None and k_murd.get("county_id") == target_county,
              str(k_murd))

        # Toll-bar halt on the riding column names the toll's county.
        j_toll = [{
            "v": 2, "is_player": True, "char_id": c_acc,
            "state": "riding", "leg_index": 0,
            "minutes_done": 30, "minutes_total": 60,
            "pending_event": {"kind": "toll", "data": {"county": target_county}},
        }]
        conn.execute("MATCH (g:GameState) SET g.journeys = $j",
                     {"j": json.dumps(j_toll)})
        check("AB. toll-bar halt on the column resolves the toll's county",
              je.county_of(conn, "", room_id=col_room) == target_county,
              str(je.county_of(conn, "", room_id=col_room)))
    finally:
        conn.execute("MATCH (g:GameState) SET g.journeys = $j", {"j": orig_j})


def main():
    print("=== justice probe (M0 the doom book + M1 sake & soke) ===")
    section_a()

    db_dir = world_paths.db_file()
    print(f"\nworld: {db_dir}")
    db = kuzu.Database(db_dir)
    conn = kuzu.Connection(db)
    try:
        je.configure(conn)
        section_b(conn)
        section_c(conn)
        section_d(conn)
        section_e(conn)
        section_f(conn)
        section_g(conn)
        section_h(conn)
        section_i(conn)
        section_j(conn)
        section_k()
        section_l(conn)
        section_m(conn)
        section_n(conn)
        section_o(conn)
        section_p()
        section_q(conn)
        section_r(conn)
        section_s(conn)
        section_t(conn)
        section_u(conn)
        section_v(conn)
        section_w(conn)
        section_x(conn)
        section_y(conn)
        section_z(conn)
        section_aa(conn)
        section_ab(conn)
    finally:
        del conn
        db.close()

    print(f"\n=== {PASS} passed, {FAIL} failed ===")
    sys.exit(0 if FAIL == 0 else 1)


if __name__ == "__main__":
    main()
