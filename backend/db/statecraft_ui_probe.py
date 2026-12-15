"""
statecraft_ui_probe.py - the server reads behind the wave-3 windows (Realm
Statecraft 3.4, Argon F14): the Rulers window's Diplomacy leaf, its forms'
reads (match_candidates / match_odds / alliance_terms / call_options /
kin_match), the immediate verdicts at the talk distance, the war card's calls,
and the talk Matters drawer's Statecraft group. Offline, on a COPY:
    backend/.venv/Scripts/python.exe backend/db/run_probes.py --probe statecraft_ui_probe

  A  an unbound house: no pact, "no marriage binds your houses", a match may
     be proposed; the lord's own realm proposes to no one
  B  a pact: the leaf says allied, names the marriage, may be broken; the
     lord's own sheet lists the ally with the bond and the date
  C  a war of ours: call_options and the war card offer the ally; a call
     sent shows on the card as riding
  D  the talk distance: the ruler himself carries Propose a match and Offer
     alliance (never armed, never in VERB_LABELS, refused by resolve_verb);
     an offer of alliance face to face reads its verdict as narration
  E  the forms' reads: candidates carry the house, odds come back as words
  F  the minor fence on the dossier: a promised child is "Promised by the
     houses to", never "Betrothed to"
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
from db import alliance_probe as ap  # noqa: E402   the fixture: six crowns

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


def act(conn, **kw):
    import statecraft_api as sa
    return sa.do_act(conn, sa.ActBody(**kw))


def sheet(conn, tid):
    import rulers_api
    return rulers_api.build_sheet(conn, tid)


def run(conn):
    F = ap.Fix(conn)
    check("fixture: the lord and five independent crowns", F.ok)
    if not F.ok:
        return
    al, we = F.al, F.we
    from db import drama_actions as da, war_view
    A, B, C, D, E = F.A, F.B, F.C, F.D, F.E
    pid = F.pid
    F.clear_truces()
    # The probe owns its wars: a world may carry raging ones (the ally gate
    # refuses a lord "at war himself"), so end every one before the fixture's.
    for w0 in list(we.active_wars(conn)):
        F.end(w0)

    # ---- A: an unbound house
    s = sheet(conn, B)
    dz = s.get("diplomacy") or {}
    check("A: the leaf carries a diplomacy block at every tier", bool(dz), str(s.keys()))
    check("A: unbound - not allied, the offer refused for want of a bond",
          dz.get("allied") is False and dz.get("offer_why") == "no marriage binds your houses",
          str(dz))
    check("A: a match may be proposed to them", dz.get("can_propose") is True, str(dz))
    own = sheet(conn, A).get("diplomacy") or {}
    check("A: the lord's own realm proposes to no one",
          own.get("mine") is True and own.get("can_propose") is False, str(own))

    # ---- B: a pact
    myk = al.realm_key(conn, A)          # the crown the lord's pacts are keyed by
    ok = F.pact(A, B)
    check("B: the fixture's pact holds", ok and al.allied(conn, myk, B))
    dz = sheet(conn, B).get("diplomacy") or {}
    check("B: the leaf says allied and may be broken",
          dz.get("allied") is True and dz.get("can_break") is True, str(dz))
    check("B: the marriage binding the houses is named",
          any(b.get("kind") == "married" for b in dz.get("bonds") or []), str(dz.get("bonds")))
    rows = sheet(conn, myk).get("alliances") or []
    row = next((r for r in rows if r.get("title_id") == B), None)
    check("B: the lord's own sheet lists the ally, its bond and its date",
          bool(row) and row.get("via_bond") and row.get("since") and row.get("can_break"),
          str(rows))

    # ---- C: a war of ours, an ally to call
    war = F.war(A, C)
    opts = act(conn, action="call_options")
    w_ok = any(w["war_id"] == war["id"] for w in opts.get("wars") or [])
    ally = next((a for a in opts.get("allies") or [] if a["tid"] == B), None)
    check("C: call_options names the war and the ally, callable",
          w_ok and ally is not None and ally["why"].get(war["id"]) == "", str(opts))
    vc = war_view.ally_calls(conn, F.row(war["id"]), "attacker", "leader")
    check("C: the war card may call an ally", vc.get("can_call") is True, str(vc))
    r = act(conn, action="call_to_arms", war_id=war["id"], ally_tid=B)
    check("C: the call is sealed", r.get("ok") is True, str(r))
    vc = war_view.ally_calls(conn, F.row(war["id"]), "attacker", "leader")
    check("C: the card shows the call riding",
          any(p.get("state") in ("riding", "asked") for p in vc.get("pending") or []), str(vc))
    dz = sheet(conn, B).get("diplomacy") or {}
    check("C: the leaf's calls say the call is already out",
          any(c.get("war_id") == war["id"] and c.get("why") for c in dz.get("calls") or []),
          str(dz.get("calls")))
    F.end(war)

    # ---- D: the talk distance (the ruler himself)
    rd = F.r[D]
    chips = da.statecraft_chips(conn, pid, rd)
    verbs = {c["verb"] for c in chips}
    check("D: the ruler carries Propose a match and Offer alliance",
          {"sc_match", "sc_alliance"} <= verbs, str(chips))
    check("D: never armed, never a spoken verb",
          all(c["armed"] is False and c["verb"] not in da.VERB_LABELS
              and c["verb"] not in da.ARMED_VERBS for c in chips), str(chips))
    check("D: the chips name his house", all(c.get("house") == D for c in chips), str(chips))
    res = da.resolve_verb(conn, {"id": pid, "name": "lord"}, {"id": rd, "name": "x"},
                          "sc_match", "", "")
    check("D: a stale statecraft verb is refused by resolve_verb",
          res.get("ok") is False and res.get("applied") == "statecraft_elsewhere", str(res))
    check("D: a soul of the lord's own house binds nothing",
          da.binder_house(conn, pid, pid) == (None, None, None))
    F.bond(A, D)
    r = act(conn, action="offer_alliance", ally_tid=D, via="present")
    check("D: an offer face to face is answered at once, as narration",
          r.get("ok") is True and r.get("verdict") in ("accepted", "refused", "void")
          and len(r.get("lines") or []) == 1, str(r))
    from db import diplomacy as _dp
    check("D: (FX F2) no reply letter is spawned for the face-to-face offer",
          not [i for i in _dp.load_state(conn)["instruments"].values()
               if i["kind"] == "alliance_reply" and i.get("reply_of") == r.get("inst_id")],
          str(r))
    if r.get("verdict") == "accepted":
        chips = da.statecraft_chips(conn, pid, rd)
        check("D: once allied, Offer alliance leaves the group",
              "sc_alliance" not in {c["verb"] for c in chips}, str(chips))

    # ---- E: the forms' reads
    cand = act(conn, action="match_candidates", target_tid=E)
    check("E: candidates name the house and its ruler",
          cand.get("ok") is True and cand.get("house") and (cand.get("ruler") or {}).get("cid") == F.r[E],
          str({k: cand.get(k) for k in ("ok", "house", "ruler", "reason")}))
    # E is unbound BY CONSTRUCTION here (nothing has bound it yet - the match below comes after):
    # the reason must come back, asserted unconditionally.
    _dze = sheet(conn, E).get("diplomacy") or {}
    check("E: the house is unbound by construction before the match",
          _dze.get("allied") is False and _dze.get("offer_why") == "no marriage binds your houses", str(_dze))
    at = act(conn, action="alliance_terms", ally_tid=E)
    check("E: alliance terms for an unbound house give the reason",
          at.get("why") == "no marriage binds your houses", str(at))
    pair, house = None, E
    for h in (E, F.F, C, B, D):
        cd = act(conn, action="match_candidates", target_tid=h)
        pair = next((p for p in cd.get("pairs") or [] if p.get("ok")), None)
        if pair:
            house = h
            break
    if pair:
        o = act(conn, action="match_odds", target_tid=house, ours_cid=pair["ours"],
                theirs_cid=pair["theirs"], matrilineal=True, alliance=True, via="letter")
        check("E: the odds come back as WORDS, never a number",
              o.get("ok") is True and isinstance(o.get("word"), str) and o.get("word")
              and not any(ch.isdigit() for ch in o.get("word")), str(o))
        pm = act(conn, action="propose_match", target_tid=house, ours_cid=pair["ours"],
                 theirs_cid=pair["theirs"], via="present")
        check("E: a match proposed face to face is answered at once, as narration",
              pm.get("ok") is True and pm.get("verdict") in ("accepted", "refused", "void")
              and len(pm.get("lines") or []) == 1, str(pm))
        check("E: (FX F2) no match_reply letter rides back for a face-to-face proposal",
              not [i for i in _dp.load_state(conn)["instruments"].values()
                   if i["kind"] == "match_reply" and i.get("reply_of") == pm.get("inst_id")],
              str(pm))
        again = act(conn, action="match_candidates", target_tid=house)
        check("E: the promised (or refused) pair is no longer offered as if nothing happened",
              pm.get("verdict") != "accepted"
              or pair["ours"] not in {x["cid"] for x in again.get("ours") or []}, str(again.get("ours")))
    else:
        print("  (E: no eligible pair between the houses on this world; odds unchecked)")
    me = act(conn, action="match_candidates", target_tid=A)
    check("E: a match with the lord's own house is refused", me.get("ok") is False, str(me))

    # ---- F: the minor fence on the dossier
    from db import ages, contact_engine
    today = F.now()
    t = datetime.date.fromordinal(today)
    kid = None
    # a child of a ruling house (the lord's own first, else any ruler's): a
    # ruling house's promise is heraldry, so the dossier may read it
    kids = ap.rows(conn, "MATCH (p:Character)-[:HOLDS_TITLE]->(:TitleNode), "
                         "(p)-[:IS_PARENT_OF]->(k:Character) "
                         "WHERE coalesce(k.is_dead, false) = false AND k.dob IS NOT NULL "
                         "RETURN DISTINCT k.id, k.dob, p.id = $pid ORDER BY k.id",
                   {"pid": pid})
    kids.sort(key=lambda r: (not r[2], r[0]))
    for c, d, _mine in kids:
        age = t.year - d.year - ((t.month, t.day) < (d.month, d.day))
        if ages.INFANT_AGE <= age < ages.ADULT_AGE and c not in F.r.values():
            kid = c
            break
    other = next(r for r in (F.r[E], F.r[F.F]) if r != kid)
    if kid:
        for x, y in ((kid, other), (other, kid)):
            conn.execute("MATCH (x:Character {id: $x}), (y:Character {id: $y}) "
                         "CREATE (x)-[:BETROTHED_TO]->(y)", {"x": x, "y": y})
        km = act(conn, action="kin_match", cid=kid)
        pr = km.get("promise") or {}
        check("F: a promised child reads 'Promised by the houses to', never 'Betrothed'",
              pr.get("word") == "Promised by the houses to" and contact_engine.romance_barred(conn, kid, other),
              str(km))
        check("F: no match is sought for a child already promised", km.get("seek") is False, str(km))
    else:
        print("  (F: the lord has no child of the house between two and sixteen; fence unchecked)")
    # FX F7: "promised match" only while the fence bars; two adults are betrothed
    from db import calendar_view as _cv
    real_rb = contact_engine.romance_barred
    try:
        contact_engine.romance_barred = lambda c, a, b: True
        w_minor = _cv.promise_word(conn, "x", "y", "promised match")
        contact_engine.romance_barred = lambda c, a, b: False
        w_adult = _cv.promise_word(conn, "x", "y", "promised match")
    finally:
        contact_engine.romance_barred = real_rb
    check("F: (FX F7) the calendar word is 'promised match' for a minor, 'betrothed' for adults",
          w_minor == "promised match" and w_adult == "betrothed"
          and _cv.promise_word(conn, "x", "y", "wife") == "wife", f"{w_minor} {w_adult}")
    km = act(conn, action="kin_match", cid="no_such_soul")
    check("F: an unknown soul is neither sought nor promised",
          km.get("seek") is False and km.get("promise") is None, str(km))


def main():
    print("=== statecraft ui probe ===")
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
