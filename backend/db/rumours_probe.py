"""Offline probe for W6a — THE WORD: how rumours are born — garbled, invented,
planted (`rumours.py`, `word_spread.py`, `main.py`, `deed_record.py`, `deeds.py`).

Run:
    backend/.venv/Scripts/python.exe backend/db/run_probes.py --probe rumours_probe
"""
import os
import sys
import traceback

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
if not os.environ.get("SOVEREIGN_WORLD_DIR"):
    print("REFUSING to run: SOVEREIGN_WORLD_DIR unset - use the runner "
          "(the live world must never be opened by a probe).")
    sys.exit(2)
os.environ.setdefault("SOVEREIGN_NO_LLM", "1")

import main  # noqa: E402  - boots the world copy exactly as uvicorn would
import justice_api  # noqa: E402
import move_engine  # noqa: E402
from db import (  # noqa: E402
    acquaintance,
    deed_record,
    deeds,
    drama_engine,
    name_knowledge,
    noble_travel,
    rumours,
    word,
    word_spread,
)

conn = main.conn
deeds.ensure_schema(conn)
name_knowledge.ensure_schema(conn)

fails = []
TOTAL = 0


def check(label, ok, detail=""):
    global TOTAL
    TOTAL += 1
    tag = "PASS" if ok else "FAIL"
    print(f"  [{tag}] {label}" + (f" ({detail})" if detail else ""))
    if not ok:
        fails.append(label)


def _holds(cid, did):
    r = word._one(
        conn,
        "MATCH (:Character {id: $c})-[r:KNOWS_DEED]->(:Deed {id: $d}) "
        "RETURN r.via, coalesce(r.source, '')",
        {"c": cid, "d": did})
    return (r[0] or "", r[1] or "") if r else ("", "")


def _set_edge(table, a, b, score):
    conn.execute(
        f"MATCH (:Character {{id: $a}})-[r:{table}]->(:Character {{id: $b}}) "
        f"DELETE r", {"a": a, "b": b})
    conn.execute(
        f"MATCH (a:Character {{id: $a}}), (b:Character {{id: $b}}) "
        f"CREATE (a)-[:{table} {{score: $s}}]->(b)",
        {"a": a, "b": b, "s": int(score)})


now = drama_engine.now_abs(conn)
day_ord = now // 1440

pid = word._one(
    conn, "MATCH (c:Character) WHERE 'Player' IN c.roles RETURN c.id "
          "ORDER BY c.id LIMIT 1")[0]
fort_id = noble_travel._fort_of(pid)
keep_rows = word._rows(
    conn,
    "MATCH (f:LocationNode {id: $f})-[:CONTAINS]->(s:LocationNode) "
    "WHERE s.type = 'Structure' RETURN s.id, s.name ORDER BY s.id",
    {"f": fort_id})
keep_id = next((k[0] for k in keep_rows if "Keep" in (k[1] or "")),
               keep_rows[0][0] if keep_rows else None)
main.travel_to_room(main.TravelRequest(room_id=keep_id))
room_id = main.character_locations.get(pid)
assert room_id, "the player stands nowhere"

_today = word._one(conn, "MATCH (g:GameState) RETURN g.current_date")[0]
_prisoners = {r[0] for r in word._rows(
    conn, "MATCH (c:Character)-[:PRISONER_OF]->(:TitleNode) RETURN c.id")}


def _pick_grown():
    found = word._rows(
        conn,
        "MATCH (c:Character) WHERE coalesce(c.is_placeholder, false) = false "
        "AND coalesce(c.is_dead, false) = false "
        "AND NOT 'Player' IN c.roles AND c.dob IS NOT NULL "
        "RETURN c.id, c.name, c.dob ORDER BY c.id")
    return [r for r in found
            if r[0] not in _prisoners and (_today - r[2]).days >= 20 * 365]


_grown = _pick_grown()
if len(_grown) < 8:
    import datetime as _dt
    from db import placeholder_generator as _pg
    _mint_dob = _today - _dt.timedelta(days=25 * 365)
    for _idx in range(8 - len(_grown)):
        _mcid = f"ch_rumours_probe_{_idx}"
        _mname = f"{_pg.MALE_NAMES[_idx % len(_pg.MALE_NAMES)]} of Northwatch"
        _pg.insert_placeholder_char(
            conn, _mcid, _mname, _mint_dob, "Male",
            is_noble=True, roles=["Resident", "Courtier"],
            visible_traits=["Honest"])
        conn.execute(
            "MATCH (c:Character {id: $id}) SET c.is_placeholder = false",
            {"id": _mcid})
        conn.execute(
            "MATCH (c:Character {id: $c}), (l:LocationNode {id: $l}) "
            "CREATE (c)-[:LOCATED_IN]->(l)",
            {"c": _mcid, "l": room_id})
    _grown = _pick_grown()
assert len(_grown) >= 8, f"need >=8 grown NPCs, got {len(_grown)}"
S, B1, B2, D1, D2, V1, V2, UNK = [r[0] for r in _grown[:8]]
for _c in (S, B1, B2, D1, D2, V1, V2):
    move_engine._write_both(_c, room_id)

player, _npcs = main.fetch_characters(conn, scene_ids=[pid, S, B1, B2, D1, D2, V1, V2])
_by_id = {n["id"]: n for n in _npcs}
D1_NAME = _grown[3][1] or D1
D2_NAME = _grown[4][1] or D2

saved_garble_odds = rumours.GARBLE_ODDS
saved_invent_odds = rumours.INVENT_ODDS
saved_members = set(main.active_parley_members)
saved_pwhisper = main.player_whispering
saved_locs = dict(main.character_locations)

try:
    # Ensure pid and S know D1, D2, V1, V2, B1, B2, and UNK is unknown to pid.
    for target in (S, B1, B2, D1, D2, V1, V2):
        acquaintance.ensure_has_met(conn, pid, target)
        name_knowledge.ensure_knows_name(conn, pid, target, "met", now - 100)
        acquaintance.ensure_has_met(conn, S, target)
        name_knowledge.ensure_knows_name(conn, S, target, "met", now - 100)
    conn.execute(
        "MATCH (:Character {id: $p})-[r:KNOWS_NAME]->(:Character {id: $u}) "
        "DELETE r", {"p": pid, "u": UNK})
    for _q in ("MATCH (:Character {id: $p})-[r:HAS_MET]->(:Character {id: $u}) DELETE r",
               "MATCH (:Character {id: $p})<-[r:HAS_MET]-(:Character {id: $u}) DELETE r"):
        conn.execute(_q, {"p": pid, "u": UNK})   # Kuzu refuses an undirected DELETE

    # -----------------------------------------------------------------------
    # (a) mint writes rumour=true, ALLEGED_IN, no INVOLVED_IN, no KNOWS_DEED;
    #     the deed renders with the alleged actor named (and 'someone' when a
    #     two-role kind has one alleged role).
    # -----------------------------------------------------------------------
    print("\n=== (a) rumours.mint store invariants & rendering ===")
    r_mint = rumours.mint(
        conn, "theft", [(D1, "actor")],
        origin="planted", by=pid, minute=now, place_id=room_id, fort_id=fort_id)
    r_mint_dup = rumours.mint(
        conn, "theft", [(D1, "actor")],
        origin="planted", by=pid, minute=now + 5, place_id=room_id,
        fort_id=fort_id)
    d_mint = deeds.get(conn, r_mint)
    check("(a.1) mint returns a deterministic id (idempotent on same day)",
          bool(r_mint) and r_mint == r_mint_dup, f"{r_mint} vs {r_mint_dup}")
    check("(a.2) Deed row has rumour=true, rumour_origin, rumour_by",
          bool(d_mint)
          and d_mint.get("rumour") is True
          and d_mint.get("rumour_origin") == "planted"
          and d_mint.get("rumour_by") == pid,
          str(d_mint))
    check("(a.3) ALLEGED_IN holds the cast; INVOLVED_IN and KNOWS_DEED are empty",
          deeds.cast_of(conn, r_mint) == [(D1, "actor")]
          and deeds.involved(conn, r_mint) == []
          and deeds.knowers(conn, r_mint) == []
          and deeds.cast_of(conn, d_mint) == [(D1, "actor")])
    sent_a = justice_api.deed_sentence(conn, d_mint, pid, now)
    check("(a.4) rumour renders with the alleged actor named",
          D1_NAME in sent_a, f"got {sent_a!r}")

    r_one_role = rumours.mint(
        conn, "murder", [(D1, "actor")],
        origin="planted", by=pid, minute=now, place_id=room_id, fort_id=fort_id)
    sent_one = justice_api.deed_sentence(conn, r_one_role, pid, now)
    rec_one = deed_record.render(
        deeds.get(conn, r_one_role), deeds.cast_of(conn, r_one_role),
        nm=deeds.viewer_namer(conn, pid), viewer=pid, secret_ok=True)
    check("(a.5) two-role kind with one ALLEGED_IN role renders 'someone' in both renderers",
          D1_NAME in sent_one and "someone" in sent_one
          and D1_NAME in rec_one and "someone" in rec_one,
          f"sent={sent_one!r} rec={rec_one!r}")

    # -----------------------------------------------------------------------
    # (b) Garbling in passing: GARBLE_ODDS=1 swaps actor for another household
    #     soul known to teller with rumour_of=true_deed; odds=0 passes truth;
    #     a news deed never garbles.
    # -----------------------------------------------------------------------
    print("\n=== (b) maybe_garble & daily_pass garbling ===")
    true_crime = deeds.record(
        conn, "theft", D1, victim_id=V1, place_id=room_id, fort_id=fort_id,
        minute=now, deed_id="deed_probe_w6a_true_theft")
    news_deed = deeds.record(
        conn, "feast_held", D1, place_id=room_id, fort_id=fort_id,
        minute=now, deed_id="deed_probe_w6a_news_feast")

    rumours.GARBLE_ODDS = 0.0
    out_zero = rumours.maybe_garble(conn, S, B1, true_crime, day_ord)
    check("(b.1) with GARBLE_ODDS=0 the true deed id passes unchanged",
          out_zero == true_crime, f"got {out_zero}")

    rumours.GARBLE_ODDS = 1.0
    out_news = rumours.maybe_garble(conn, S, B1, news_deed, day_ord)
    check("(b.2) a news deed (feast_held) never garbles even with GARBLE_ODDS=1",
          out_news == news_deed, f"got {out_news}")

    out_garb = rumours.maybe_garble(conn, S, B1, true_crime, day_ord)
    d_garb = deeds.get(conn, out_garb)
    garb_cast = deeds.cast_of(conn, d_garb) if d_garb else []
    garb_actor = next((c for c, r in garb_cast if r == "actor"), "")
    house_d1 = rumours._household_of(conn, D1, fallback_fort=fort_id)
    check("(b.3) with GARBLE_ODDS=1 a crime-side deed mints a garbled rumour",
          bool(d_garb)
          and out_garb != true_crime
          and d_garb.get("rumour") is True
          and d_garb.get("rumour_of") == true_crime
          and d_garb.get("rumour_origin") == "garbled"
          and d_garb.get("rumour_by") == S,
          str(d_garb))
    check("(b.4) garbled rumour swaps actor for another household soul known to teller",
          bool(garb_actor)
          and garb_actor != D1
          and garb_actor in house_d1
          and rumours._knows_soul(conn, S, garb_actor),
          f"actor={garb_actor} D1={D1}")

    # Verify via word_spread._spread that hearer learns the garbled rumour via 'told', source=S
    conn.execute("MATCH (:Character)-[r:KNOWS_DEED]->(:Deed {id: $d}) DELETE r",
                 {"d": out_garb})
    conn.execute("MATCH (:Character {id: $c})-[r:KNOWS_DEED]->(:Deed) DELETE r",
                 {"c": B1})
    # Ensure S is the sole eligible teller of true_crime (D1/V1 are also in
    # room_id and could otherwise outscore S for B1 in wins[B1]).
    conn.execute(
        "MATCH (c:Character)-[r:KNOWS_DEED]->(:Deed {id: $d}) "
        "WHERE c.id <> $s DELETE r",
        {"d": true_crime, "s": S})
    deeds.learn(conn, S, true_crime, "saw", now - 120, feel=False, queue=False)
    conn.execute(
        "MATCH (a:Character {id: $a}), (b:Character {id: $b}) "
        "CREATE (a)-[:IS_FRIEND]->(b)", {"a": S, "b": B1})
    _set_edge("OPINION_OF", S, B1, 60)
    _set_edge("TRUST_OF", S, B1, 60)
    # Force telling odds to 1.0 (raise ODDS_CAP and partner/place caps so S's
    # traits, regard for D1, or family size cannot skip B1 on any world).
    saved_base = dict(word_spread.BASE_ODDS)
    saved_odds_cap = word_spread.ODDS_CAP
    saved_ppd = word_spread.PARTNERS_PER_DAY
    saved_mpdp = word_spread.MAX_PER_DEED_PLACE
    try:
        word_spread.BASE_ODDS["private"] = 100.0
        word_spread.BASE_ODDS["public"] = 100.0
        word_spread.ODDS_CAP = 1.0
        word_spread.PARTNERS_PER_DAY = max(saved_ppd, 64)
        word_spread.MAX_PER_DEED_PLACE = max(saved_mpdp, 64)
        word_spread._spread(
            conn, day_ord, {"places": 0, "deeds": 0, "learned": 0, "word": ""},
            travelling=(), dry=False, tell_lord=False)
    finally:
        word_spread.BASE_ODDS.update(saved_base)
        word_spread.ODDS_CAP = saved_odds_cap
        word_spread.PARTNERS_PER_DAY = saved_ppd
        word_spread.MAX_PER_DEED_PLACE = saved_mpdp
    b1_garb = word._rows(
        conn,
        "MATCH (:Character {id: $c})-[r:KNOWS_DEED]->(d:Deed) "
        "WHERE coalesce(d.rumour, false) = true AND d.rumour_of = $t "
        "RETURN d.id, r.via, coalesce(r.source, '') ORDER BY d.id",
        {"c": B1, "t": true_crime})
    check("(b.5) daily pass telling with GARBLE_ODDS=1 teaches hearer the garbled rumour (via='told', source=teller)",
          bool(b1_garb) and b1_garb[0][1] == "told" and b1_garb[0][2] == S,
          str(b1_garb))
    rumours.GARBLE_ODDS = saved_garble_odds

    # -----------------------------------------------------------------------
    # (c) Invented rumours: a Deceitful soul with opinion <= -60 of a rival
    #     invents at most one rumour in 90 days (odds forced to 1); a
    #     non-Deceitful soul (even Vengeful with opinion -80) never invents.
    # -----------------------------------------------------------------------
    print("\n=== (c) invent_daily: Deceitful vs non-Deceitful & 90-day cap ===")
    conn.execute(
        "MATCH (c:Character {id: $c}) "
        "SET c.visible_traits = ['Deceitful'], c.hidden_traits = []",
        {"c": V1})
    conn.execute(
        "MATCH (c:Character {id: $c}) "
        "SET c.visible_traits = ['Vengeful'], c.hidden_traits = []",
        {"c": V2})
    # The inventor picks the soul he thinks WORST of; a world may hand him an
    # older grudge, so D2 must be his only one (the rule tested is the pick).
    for _inv in (V1, V2):
        conn.execute(
            "MATCH (:Character {id: $a})-[r:OPINION_OF]->(b:Character) "
            "WHERE r.score <= -60 AND b.id <> $t SET r.score = 0",
            {"a": _inv, "t": D2})
    _set_edge("OPINION_OF", V1, D2, -80)
    _set_edge("OPINION_OF", V2, D2, -80)
    acquaintance.ensure_has_met(conn, V1, D2)
    acquaintance.ensure_has_met(conn, V2, D2)
    conn.execute(
        "MATCH (d:Deed) WHERE coalesce(d.rumour, false) = true "
        "AND d.rumour_by IN $ids DETACH DELETE d",
        {"ids": [V1, V2]})

    rumours.INVENT_ODDS = 1.0
    invented_90 = []
    for d_step in range(day_ord, day_ord + 90):
        invented_90.extend(rumours.invent_daily(conn, d_step, souls=[V1, V2]))
    rumours.INVENT_ODDS = saved_invent_odds

    v1_inv = word._rows(
        conn,
        "MATCH (d:Deed) WHERE coalesce(d.rumour, false) = true "
        "AND d.rumour_origin = 'invented' AND d.rumour_by = $c RETURN d.id",
        {"c": V1})
    v2_inv = word._rows(
        conn,
        "MATCH (d:Deed) WHERE coalesce(d.rumour, false) = true "
        "AND d.rumour_origin = 'invented' AND d.rumour_by = $c RETURN d.id",
        {"c": V2})
    check("(c.1) Deceitful soul with opinion -80 invents exactly 1 rumour across 90 days",
          len(invented_90) == 1 and len(v1_inv) == 1,
          f"invented_90={invented_90} v1_inv={v1_inv}")
    check("(c.2) non-Deceitful (Vengeful) soul with opinion -80 never invents",
          len(v2_inv) == 0, f"v2_inv={v2_inv}")
    inv_id = v1_inv[0][0] if v1_inv else ""
    check("(c.3) inventor holds the invented rumour via 'did' and target is ALLEGED_IN actor",
          bool(inv_id)
          and _holds(V1, inv_id)[0] == "did"
          # C5g-2b: the tale's cast now comes from tale_plan (a partner / victim may ride with the target)
          and (D2, "actor") in deeds.cast_of(conn, inv_id))

    # -----------------------------------------------------------------------
    # (d) Plant chip in main._deed_chips: mints planted rumour, teaches earshot
    #     with source=player, verdict carries the deed; unknown soul refused.
    # -----------------------------------------------------------------------
    print("\n=== (d) main._deed_chips 'plant' verb ===")
    main.active_parley_members.clear()
    main.active_parley_members.update([pid, S, B1])
    main.player_whispering = False
    main.character_locations[pid] = room_id
    main.character_locations[S] = room_id
    main.character_locations[B1] = room_id

    out_ref = {}
    _a, _c, v_ref = main._deed_chips(
        conn, player, [_by_id[S], _by_id[B1]],
        [{"verb": "plant", "who_cid": UNK, "kind": "theft"}],
        "", now + 10, out=out_ref)
    check("(d.1) planting about an unknown soul is refused with exact line",
          len(v_ref) == 1
          and v_ref[0].get("outcome") == "impossible"
          and v_ref[0].get("line") == "*You know no one by that name.*",
          str(v_ref))

    out_pl = {}
    _a, _c, v_pl = main._deed_chips(
        conn, player, [_by_id[S], _by_id[B1]],
        [{"verb": "plant", "who_cid": D2, "kind": "theft"}],
        "", now + 20, out=out_pl)
    planted_id = (out_pl.get("plant") or {}).get("deed_id") or ""
    d_planted = deeds.get(conn, planted_id) if planted_id else None
    sent_pl = (justice_api.deed_sentence(conn, planted_id, pid, now + 20)
               if planted_id else "")
    check("(d.2) plant chip mints a planted rumour (rumour=true, origin='planted', by=player)",
          bool(d_planted)
          and d_planted.get("rumour") is True
          and d_planted.get("rumour_origin") == "planted"
          and d_planted.get("rumour_by") == pid
          and _holds(pid, planted_id)[0] == "did",
          str(d_planted))
    check("(d.3) plant chip teaches earshot listeners via 'told' with source=player",
          _holds(S, planted_id) == ("told", pid)
          and _holds(B1, planted_id) == ("told", pid),
          f"S={_holds(S, planted_id)} B1={_holds(B1, planted_id)}")
    check("(d.4) plant chip verdict line is '*You let it be known that {line}.*' with deed_sentence",
          len(v_pl) == 1
          and v_pl[0].get("outcome") == "done"
          and bool(sent_pl)
          and v_pl[0].get("line") == f"*You let it be known that {sent_pl.rstrip('.')}.*"
          and D2_NAME in v_pl[0].get("line", ""),
          f"verdict={v_pl} sent={sent_pl!r}")

    # -----------------------------------------------------------------------
    # (e) mint_slander makes a slander deed for planted / invented rumours
    #     and None for garbled.
    # -----------------------------------------------------------------------
    print("\n=== (e) rumours.mint_slander ===")
    sl_planted = rumours.mint_slander(conn, planted_id, minute=now + 30)
    sl_invented = rumours.mint_slander(conn, inv_id, minute=now + 30)
    sl_garbled = rumours.mint_slander(conn, out_garb, minute=now + 30)
    d_sl_pl = deeds.get(conn, sl_planted) if sl_planted else None
    d_sl_inv = deeds.get(conn, sl_invented) if sl_invented else None
    check("(e.1) mint_slander mints a real slander deed for planted rumour (actor=player, victim=D2)",
          bool(d_sl_pl)
          and d_sl_pl.get("kind") == "slander"
          and d_sl_pl.get("rumour") is False
          and d_sl_pl.get("victim_id") == D2
          and (pid, "actor") in deeds.involved(conn, sl_planted)
          and (D2, "victim") in deeds.involved(conn, sl_planted),
          str(d_sl_pl))
    check("(e.2) mint_slander mints a real slander deed for invented rumour (actor=V1, victim=D2)",
          bool(d_sl_inv)
          and d_sl_inv.get("kind") == "slander"
          and d_sl_inv.get("rumour") is False
          and d_sl_inv.get("victim_id") == D2
          and (V1, "actor") in deeds.involved(conn, sl_invented)
          and (D2, "victim") in deeds.involved(conn, sl_invented),
          str(d_sl_inv))
    check("(e.3) mint_slander returns None for a garbled rumour",
          sl_garbled is None, f"got {sl_garbled}")

    # -----------------------------------------------------------------------
    # (f) A rumour is never in anyone's INVOLVED_IN, so memory / esteem /
    #     record readers never see it as a deed done by the alleged actor.
    # -----------------------------------------------------------------------
    print("\n=== (f) Rumours never enter INVOLVED_IN ===")
    inv_edges_on_rumours = word._rows(
        conn,
        "MATCH (c:Character)-[r:INVOLVED_IN]->(d:Deed) "
        "WHERE coalesce(d.rumour, false) = true RETURN c.id, d.id")
    d2_own_ids = [d["id"] for d in deeds.deeds_of(conn, D2, limit=200)]
    d2_own_lines = deed_record.lines(conn, pid, d2_own_ids, limit=50)
    # by id, not by wording: the planted rumour is not among D2's own deeds
    planted_in_d2_record = bool(planted_id) and planted_id in d2_own_ids
    check("(f.1) zero INVOLVED_IN edges point to any rumour Deed",
          inv_edges_on_rumours == [], str(inv_edges_on_rumours))
    check("(f.2) deed_record.lines (INVOLVED_IN reader) for alleged actor excludes the rumour",
          not planted_in_d2_record, str(d2_own_lines))

except Exception:
    traceback.print_exc()
    check("no crash during rumours_probe", False, "unhandled exception")
finally:
    rumours.GARBLE_ODDS = saved_garble_odds
    rumours.INVENT_ODDS = saved_invent_odds
    main.active_parley_members.clear()
    main.active_parley_members.update(saved_members)
    main.player_whispering = saved_pwhisper
    main.character_locations.clear()
    main.character_locations.update(saved_locs)

print(f"\nrumours_probe: {TOTAL - len(fails)}/{TOTAL} passed")
print(f"{TOTAL - len(fails)} passed, {len(fails)} failed")   # the runner reads this line
if fails:
    print("FAILED:", fails)
    sys.exit(1)
sys.exit(0)
