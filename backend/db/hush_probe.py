"""
hush_probe.py — THE WORD W4b:
  (a) the Tell chip teaches an earshot bystander who is not in the talk, not
      when whispered; names travel; the narration and the session_history line
      carry the deed;
  (b) tellable_deeds now offers the player's own deed and a blameless one,
      never a 'disbelieved' one, and carries belief / told_by;
  (c) a successful hush writes hushed_by / hush_day / hush_how and the hushed
      soul tells nothing in the daily pass (tell_odds 0);
  (d) failure lowers opinion and trust by 10 and writes nothing;
  (e) a threatened hush lapses when fear falls below 40, a paid one when
      opinion falls below 0;
  (f) the lapsed soul telling it mints exactly one broken_confidence deed;
  (g) a bribed witness's hush survives a fresh connection (reload).

Run:
    backend/.venv/Scripts/python.exe backend/db/run_probes.py --probe hush_probe
"""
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
import main as m  # noqa: E402
import move_engine  # noqa: E402
import justice_api  # noqa: E402
import parley_turn as pt  # noqa: E402
from db import challenge  # noqa: E402
from db import deeds  # noqa: E402
from db import drama_engine as de  # noqa: E402
from db import idle_engine as ie  # noqa: E402
from db import justice_engine as je  # noqa: E402
from db import name_knowledge as nk  # noqa: E402
from db import word_spread as ws  # noqa: E402

conn = m.conn
deeds.configure(conn)
je.configure(conn)
justice_api.configure(conn)
nk.ensure_schema(conn)

PASSED, FAILED = [], []


def check(name, cond, detail=""):
    (PASSED if cond else FAILED).append(name)
    print(("PASS " if cond else "FAIL ") + name
          + (f" - {detail}" if detail and not cond else ""))


def finish():
    print(f"\n{len(PASSED)} passed, {len(FAILED)} failed")
    for f in FAILED:
        print(f"  FAILED: {f}")
    sys.exit(1 if FAILED else 0)


def q(query, params=None):
    res = conn.execute(query, params or {})
    out = []
    while res.has_next():
        out.append(res.get_next())
    return out


def one(query, params=None):
    rows = q(query, params)
    return rows[0] if rows else None


def char_dict(cid):
    row = one(
        "MATCH (c:Character {id: $c}) "
        "RETURN c.id, c.name, c.roles, c.gender, c.is_noble, c.gold, "
        "c.visible_traits, c.hidden_traits, c.physical_traits, "
        "c.military_strength, c.health",
        {"c": cid})
    if not row:
        return {"id": cid, "name": cid, "roles": [], "gold": 0}
    return {
        "id": row[0], "name": row[1] or cid, "roles": list(row[2] or []),
        "gender": row[3] or "Male", "is_noble": bool(row[4]),
        "gold": int(row[5] or 0), "visible_traits": list(row[6] or []),
        "hidden_traits": list(row[7] or []),
        "physical_traits": list(row[8] or []),
        "military_strength": int(row[9] or 0),
        "health": int(row[10] or 70),
    }


def edge_score(a, b, rel):
    r = one(f"MATCH (a:Character {{id: $a}})-[e:{rel}]->"
            f"(b:Character {{id: $b}}) RETURN e.score", {"a": a, "b": b})
    return int(r[0] or 0) if (r and r[0] is not None) else 0


def set_edge(a, b, rel, score):
    if one(f"MATCH (a:Character {{id: $a}})-[e:{rel}]->"
           f"(b:Character {{id: $b}}) RETURN e.score", {"a": a, "b": b}):
        conn.execute(
            f"MATCH (a:Character {{id: $a}})-[e:{rel}]->"
            f"(b:Character {{id: $b}}) SET e.score = $s",
            {"a": a, "b": b, "s": int(score)})
    else:
        conn.execute(
            f"MATCH (a:Character {{id: $a}}), (b:Character {{id: $b}}) "
            f"CREATE (a)-[:{rel} {{score: $s}}]->(b)",
            {"a": a, "b": b, "s": int(score)})


def knows_deed_row(cid, did):
    r = one(
        "MATCH (c:Character {id: $c})-[r:KNOWS_DEED]->(d:Deed {id: $d}) "
        "RETURN r.via, coalesce(r.source, ''), coalesce(r.belief, ''), "
        "coalesce(r.hushed_by, ''), coalesce(r.hush_day, 0), "
        "coalesce(r.hush_how, '')",
        {"c": cid, "d": did})
    if not r:
        return None
    return {
        "via": r[0] or "", "source": r[1] or "", "belief": r[2] or "",
        "hushed_by": r[3] or "", "hush_day": int(r[4] or 0),
        "hush_how": r[5] or "",
    }


def knows_name(knower, subject):
    return bool(one(
        "MATCH (a:Character {id: $a})-[:KNOWS_NAME]->(b:Character {id: $b}) "
        "RETURN a.id LIMIT 1", {"a": knower, "b": subject}))


p_row = one("MATCH (p:Character) WHERE 'Player' IN p.roles "
            "RETURN p.id ORDER BY p.id LIMIT 1")
pid = p_row[0] if p_row else None
check("setup: player exists", bool(pid))

room_row = one(
    "MATCH (f:LocationNode {type: 'Fortification'})-[:CONTAINS*1..4]->"
    "(r:LocationNode {type: 'Room'}) "
    "RETURN f.id, r.id ORDER BY f.id, r.id LIMIT 1")
fort_id, room_id = (room_row[0], room_row[1]) if room_row else (None, None)
check("setup: fort + room exist", bool(fort_id and room_id))

npcs = [r[0] for r in q(
    "MATCH (c:Character)-[:LOCATED_IN]->(l:LocationNode) "
    "WHERE NOT ('Player' IN c.roles) AND coalesce(c.is_dead, false) = false "
    "AND coalesce(c.is_placeholder, false) = false "
    "RETURN c.id ORDER BY c.id LIMIT 20")]
check("setup: at least 10 living NPCs", len(npcs) >= 10, str(len(npcs)))

DOER, VIC, TALKER, BYST, SRC, H1, H2, H3, W_BRIBE, H_HEAR = npcs[:10]
now = int(de.now_abs(conn) or 200000)
today = now // 1440

try:
    # The player stands where the world put him; TALKER and BYST join him
    # there (BYST is in earshot but NOT in the talk); the cast of the deed
    # (DOER, VIC) stands in another room so they are not incidental listeners.
    try:
        m.travel_to_room(m.TravelRequest(room_id=room_id))
    except Exception as exc:
        print(f"travel_to_room failed: {exc}")
    room_id = m.character_locations.get(pid) or room_id
    other_room = (one("MATCH (r:LocationNode {type: 'Room'}) WHERE r.id <> $r "
                      "RETURN r.id ORDER BY r.id LIMIT 1", {"r": room_id})
                  or [room_id])[0]
    move_engine._write_both(TALKER, room_id)
    move_engine._write_both(BYST, room_id)
    for _c in (DOER, VIC, SRC):
        move_engine._write_both(_c, other_room)
    m.active_parley_members.clear()
    m.active_parley_members.update([pid, TALKER])
    m.player_whispering = False
    m.session_history.clear()

    # Player knows DOER and VIC by name; TALKER and BYST do NOT know DOER/VIC
    # by name yet, so we can test that names travel on Tell.
    nk.ensure_knows_name(conn, pid, DOER, "met", now)
    nk.ensure_knows_name(conn, pid, VIC, "met", now)
    nk.ensure_knows_name(conn, pid, SRC, "met", now)
    for listener in (TALKER, BYST):
        for subj in (DOER, VIC):
            conn.execute(
                "MATCH (a:Character {id: $a})-[r:KNOWS_NAME]->"
                "(b:Character {id: $b}) DELETE r",
                {"a": listener, "b": subj})

    # ------------------------------------------------------------------
    # (a) The Tell chip reaches earshot (not when whispered); names travel;
    #     narration and session_history line carry the deed.
    # ------------------------------------------------------------------
    d_aloud = deeds.record(
        conn, "theft", DOER, victim_id=VIC, place_id=room_id, fort_id=fort_id,
        minute=now - 30, witnesses=(pid,), deed_id="deed_hp_aloud")
    d_whisp = deeds.record(
        conn, "assault", DOER, victim_id=VIC, place_id=room_id, fort_id=fort_id,
        minute=now - 25, witnesses=(pid,), deed_id="deed_hp_whisp")

    player_obj = char_dict(pid)
    talker_obj = char_dict(TALKER)

    # 1. Aloud tell via _deed_chips: teaches TALKER and earshot BYST.
    t_row = next((r for r in justice_api.tellable_deeds(
        conn, pid, [TALKER, BYST]) if r["deed_id"] == d_aloud), None)
    out_aloud = {}
    _a, _c, v_aloud = m._deed_chips(
        conn, player_obj, [talker_obj],
        [{"verb": "tell", "deed_id": d_aloud}],
        "", now, out=out_aloud)
    check("(a.1) aloud Tell chip teaches talk member AND earshot bystander",
          knows_deed_row(TALKER, d_aloud) is not None
          and knows_deed_row(TALKER, d_aloud)["source"] == pid
          and knows_deed_row(BYST, d_aloud) is not None
          and knows_deed_row(BYST, d_aloud)["source"] == pid,
          f"talker={knows_deed_row(TALKER, d_aloud)}, byst={knows_deed_row(BYST, d_aloud)}"
          f" aud={m._room_audience()} byst_loc={m.character_locations.get(BYST)} room={room_id}"
          f" pidroom={m.character_locations.get(pid)} v={v_aloud} out={out_aloud} trow={t_row}")
    check("(a.2) names travel: learners gain KNOWS_NAME for cast the player names",
          knows_name(TALKER, DOER) and knows_name(TALKER, VIC)
          and knows_name(BYST, DOER) and knows_name(BYST, VIC))

    p_namer = deeds.viewer_namer(conn, pid)
    expected_line = ((t_row or {}).get("text") or "").strip().rstrip(".")
    expected_narr = f"*You tell them what you know: {expected_line}.*"
    expected_hist = ("Narrator", f"You tell them what you know: {expected_line}.")
    verdict_lines = [v.get("line") for v in v_aloud]
    check("(a.3) narration line is verbatim '*You tell them what you know: {line}.*'",
          bool(expected_line) and expected_narr in verdict_lines,
          f"expected={expected_narr!r}, got={verdict_lines!r}")
    check("(a.4) session_history receives ('Narrator', 'You tell them what you know: {line}.')",
          bool(expected_line) and any(
              len(h) >= 2 and h[0] == expected_hist[0] and h[1] == expected_hist[1]
              for h in m.session_history),
          f"expected={expected_hist!r}, history={list(m.session_history)!r}")

    # 2. Whispered tell via _deed_chips: teaches TALKER only, NOT BYST.
    m.player_whispering = True
    try:
        m._deed_chips(
            conn, player_obj, [talker_obj],
            [{"verb": "tell", "deed_id": d_whisp}], "", now, out={})
    finally:
        m.player_whispering = False
    check("(a.5) whispered Tell chip teaches talk member only, not earshot bystander",
          knows_deed_row(TALKER, d_whisp) is not None
          and knows_deed_row(BYST, d_whisp) is None,
          f"talker={knows_deed_row(TALKER, d_whisp)}, byst={knows_deed_row(BYST, d_whisp)}")

    # ------------------------------------------------------------------
    # (b) tellable_deeds offers the player's own deed and a blameless one,
    #     never a 'disbelieved' one, and carries belief / told_by.
    # ------------------------------------------------------------------
    d_own = deeds.record(
        conn, "theft", pid, victim_id=VIC, place_id=room_id, fort_id=fort_id,
        minute=now - 20, deed_id="deed_hp_own")
    d_blame = deeds.record(
        conn, "feast", DOER, roles={DOER: "host", VIC: "guest"},
        place_id=room_id, fort_id=fort_id, minute=now - 18,
        witnesses=(pid,), deed_id="deed_hp_feast")
    d_told = deeds.record(
        conn, "slander", DOER, victim_id=VIC, place_id=room_id, fort_id=fort_id,
        minute=now - 15, deed_id="deed_hp_told")
    deeds.learn(conn, pid, d_told, "told", now - 14, source=SRC)
    d_dis = deeds.record(
        conn, "theft", DOER, victim_id=VIC, place_id=room_id, fort_id=fort_id,
        minute=now - 12, deed_id="deed_hp_dis")
    deeds.learn(conn, pid, d_dis, "told", now - 11, source=SRC,
                belief="disbelieved")

    t_list = justice_api.tellable_deeds(conn, pid)
    t_by_id = {r["deed_id"]: r for r in t_list}
    src_name = p_namer(SRC)
    check("(b.1) tellable_deeds includes player's own deed (via 'did')",
          d_own in t_by_id and t_by_id[d_own]["belief"] == "certain"
          and t_by_id[d_own]["told_by"] == "",
          str(t_by_id.get(d_own)))
    check("(b.2) tellable_deeds includes blameless record deed (feast) via deed_record fallback",
          d_blame in t_by_id and bool(t_by_id[d_blame].get("text"))
          and t_by_id[d_blame]["told_by"] == "",
          str(t_by_id.get(d_blame)))
    # crime-flow C2: the player may tell a deed he disbelieves (his disbelief is his own note);
    # the row is kept and carries that belief (NPC gates unchanged)
    check("(b.3) tellable_deeds keeps the player's 'disbelieved' deed, marked disbelieved",
          d_dis in t_by_id and t_by_id[d_dis]["belief"] == "disbelieved", str(t_by_id.get(d_dis)))
    check("(b.4) tellable_deeds carries belief and told_by (source's known name)",
          d_told in t_by_id
          and t_by_id[d_told]["belief"] in ("heard", "believed", "certain")
          and t_by_id[d_told]["told_by"] == src_name,
          f"got={t_by_id.get(d_told)}, expected src_name={src_name!r}")

    # ------------------------------------------------------------------
    # (c) A successful hush writes hushed_by / hush_day / hush_how and the
    #     hushed soul tells nothing in the daily pass (tell_odds 0).
    #     Also test target not holding the deed, and main.py token validation.
    # ------------------------------------------------------------------
    check("(c.0) silence tier by severity: <4 easy, 4-6 average, 7-8 hard, >=9 nigh_impossible",
          challenge.attempt_verdict("persuasion", "silence", 2)["tier"] == "easy"
          and challenge.attempt_verdict("persuasion", "silence", 5)["tier"] == "average"
          and challenge.attempt_verdict("bribery", "silence", 7)["tier"] == "hard"
          and challenge.attempt_verdict("intimidation", "silence", 9)["tier"] == "nigh_impossible"
          and challenge.attempt_verdict("seduction", "silence", 4) is None)
    check("(c.0b) stake_clause for silence carries verbatim text",
          "that they keep what they know of the theft to themselves"
          in challenge.stake_clause("persuasion", "silence", line="the theft"))

    # Token validation in main._deed_chips: valid for d_told, refused for d_dis
    att_ok, _c1, _v1 = m._deed_chips(
        conn, player_obj, [talker_obj],
        [{"verb": "attempt", "target_cid": TALKER, "ctype": "persuasion",
          "stake": "silence", "deed_id": d_told}],
        "", now)
    att_dis, _c2, _v2 = m._deed_chips(
        conn, player_obj, [talker_obj],
        [{"verb": "attempt", "target_cid": TALKER, "ctype": "persuasion",
          "stake": "silence", "deed_id": d_dis}],
        "", now)
    check("(c.0c) main._deed_chips accepts silence attempt on held deed and refuses disbelieved",
          (att_ok or {}).get("stake") == "silence"
          and (att_ok or {}).get("deed_id") == d_told
          and att_dis is None,
          f"ok={att_ok}, dis={att_dis}")

    # Public deed known by H1; make H1 and H_HEAR know each other in the same place
    d_pub = deeds.record(
        conn, "declared_war", DOER, victim_id=VIC, place_id=room_id,
        fort_id=fort_id, minute=now - 60, witnesses=(pid, H1),
        deed_id="deed_hp_pub")
    move_engine._write_both(H1, other_room)
    move_engine._write_both(H_HEAR, other_room)
    nk.ensure_knows_name(conn, H1, H_HEAR, "met", now)
    nk.ensure_knows_name(conn, H_HEAR, H1, "met", now)
    set_edge(H1, pid, "OPINION_OF", 25)

    odds_before = ws.tell_odds(conn, H1, H_HEAR, d_pub, now)
    ie.queue_deed_witness(conn, H1, d_pub, now)
    v_ok = pt._settle_hush(conn, pid, H1, "persuasion", d_pub, "success",
                           now_min=now)
    kd_h1 = knows_deed_row(H1, d_pub)
    odds_after = ws.tell_odds(conn, H1, H_HEAR, d_pub, now)
    q_after = ie._notes.get(H1, {}).get("deed_witness") or []
    check("(c.1) successful hush writes hushed_by, hush_day, hush_how='asked' and drops deed_witness",
          v_ok == "*They give their word to keep it to themselves.*"
          and kd_h1 is not None
          and kd_h1["hushed_by"] == pid
          and kd_h1["hush_day"] == today
          and kd_h1["hush_how"] == "asked"
          and all(e.get("deed_id") != d_pub for e in q_after),
          f"verdict={v_ok!r}, kd={kd_h1}, queue={q_after}")
    check("(c.2) hushed soul has tell_odds == 0 (was > 0 before)",
          odds_before > 0 and odds_after == 0.0,
          f"before={odds_before}, after={odds_after}")

    # Target does NOT hold the deed -> no write, "*They seem not to know what you mean.*"
    v_unknown = pt._settle_hush(conn, pid, H2, "persuasion", d_pub, "success",
                                now_min=now)
    check("(c.3) hushing a soul who does not hold the deed writes nothing and returns verbatim verdict",
          v_unknown == "*They seem not to know what you mean.*"
          and knows_deed_row(H2, d_pub) is None,
          f"verdict={v_unknown!r}, kd={knows_deed_row(H2, d_pub)}")

    # ------------------------------------------------------------------
    # (d) Failure lowers opinion and trust by 10 and writes nothing.
    # ------------------------------------------------------------------
    deeds.learn(conn, H2, d_pub, "saw", now - 50)
    set_edge(H2, pid, "OPINION_OF", 20)
    set_edge(H2, pid, "TRUST_OF", 15)
    v_fail = pt._settle_hush(conn, pid, H2, "intimidation", d_pub,
                             "full_failure", now_min=now)
    kd_h2 = knows_deed_row(H2, d_pub)
    check("(d) failed hush lowers OPINION_OF and TRUST_OF by 10 and writes no hush",
          v_fail == "*They will promise nothing.*"
          and edge_score(H2, pid, "OPINION_OF") == 10
          and edge_score(H2, pid, "TRUST_OF") == 5
          and kd_h2 is not None
          and kd_h2["hushed_by"] == ""
          and kd_h2["hush_how"] == "",
          f"verdict={v_fail!r}, op={edge_score(H2, pid, 'OPINION_OF')}, "
          f"tr={edge_score(H2, pid, 'TRUST_OF')}, kd={kd_h2}")

    # ------------------------------------------------------------------
    # (e) A threatened hush lapses when fear falls below 40, a paid one
    #     when opinion falls below 0.
    # ------------------------------------------------------------------
    deeds.learn(conn, H3, d_pub, "saw", now - 50)
    pt._settle_hush(conn, pid, H2, "intimidation", d_pub, "success",
                    now_min=now)
    pt._settle_hush(conn, pid, H3, "bribery", d_pub, "partial_success",
                    now_min=now)

    # While fear >= 40 and opinion >= 0, both hushes hold.
    set_edge(H2, pid, "FEAR_OF", 45)
    set_edge(H3, pid, "OPINION_OF", 5)
    ws.lapse_hushes(conn, today)
    check("(e.1) threatened hush holds at fear 45 and paid hush holds at opinion 5",
          knows_deed_row(H2, d_pub)["hushed_by"] == pid
          and knows_deed_row(H2, d_pub)["hush_how"] == "threatened"
          and knows_deed_row(H3, d_pub)["hushed_by"] == pid
          and knows_deed_row(H3, d_pub)["hush_how"] == "paid",
          f"h2={knows_deed_row(H2, d_pub)}, h3={knows_deed_row(H3, d_pub)}")

    # Drop fear to 35 (< 40) and opinion to -5 (< 0): both lapse.
    set_edge(H2, pid, "FEAR_OF", 35)
    set_edge(H3, pid, "OPINION_OF", -5)
    ws.lapse_hushes(conn, today)
    kd_h2_lapsed = knows_deed_row(H2, d_pub)
    kd_h3_lapsed = knows_deed_row(H3, d_pub)
    check("(e.2) threatened hush lapses below fear 40 -> hushed_by='', hush_how='lapsed:threatened', hush_day kept",
          kd_h2_lapsed["hushed_by"] == ""
          and kd_h2_lapsed["hush_how"] == "lapsed:threatened"
          and kd_h2_lapsed["hush_day"] == today,
          str(kd_h2_lapsed))
    check("(e.3) paid hush lapses below opinion 0 -> hushed_by='', hush_how='lapsed:paid', hush_day kept",
          kd_h3_lapsed["hushed_by"] == ""
          and kd_h3_lapsed["hush_how"] == "lapsed:paid"
          and kd_h3_lapsed["hush_day"] == today,
          str(kd_h3_lapsed))

    # ------------------------------------------------------------------
    # (f) The lapsed soul telling it mints exactly one broken_confidence deed.
    # ------------------------------------------------------------------
    bc1 = ws.on_told_by(conn, H2, d_pub, now + 10)
    bc2 = ws.on_told_by(conn, H2, d_pub, now + 20)
    bc_rows = q(
        "MATCH (d:Deed {kind: 'broken_confidence', ref_id: $r}) "
        "RETURN d.id, d.victim_id", {"r": d_pub})
    bc_cast = deeds.cast_of(conn, bc1) if bc1 else []
    check("(f) lapsed soul telling the deed mints exactly ONE broken_confidence deed (actor=teller, victim=old husher)",
          bool(bc1) and bc1 == bc2 and len(bc_rows) == 1
          and bc_rows[0][1] == pid
          and (H2, "actor") in bc_cast and (pid, "victim") in bc_cast,
          f"bc1={bc1}, bc2={bc2}, rows={bc_rows}, cast={bc_cast}")

    # ------------------------------------------------------------------
    # (g) A bribed witness's hush survives a fresh connection (reload).
    # ------------------------------------------------------------------
    d_lord_crime = deeds.record(
        conn, "theft", pid, victim_id=VIC, place_id=room_id, fort_id=fort_id,
        minute=now - 5, witnesses=(W_BRIBE,), deed_id="deed_hp_lord_bribe")
    ie.queue_deed_witness(conn, W_BRIBE, d_lord_crime, now - 5)
    ie._note(pid).get("bribed", {}).clear()
    pt._lord_bribe_effects(
        conn, char_dict(pid), char_dict(W_BRIBE), "probe", now)

    fresh_conn = kuzu.Connection(m.db)
    try:
        r_rel = fresh_conn.execute(
            "MATCH (c:Character {id: $c})-[r:KNOWS_DEED]->(d:Deed {id: $d}) "
            "RETURN r.hushed_by, r.hush_day, r.hush_how",
            {"c": W_BRIBE, "d": d_lord_crime})
        rel_row = r_rel.get_next() if r_rel.has_next() else None
    finally:
        fresh_conn.close()
    check("(g) bribed witness's hush ('paid') survives a fresh connection",
          rel_row is not None
          and rel_row[0] == pid
          and int(rel_row[1] or 0) == today
          and rel_row[2] == "paid",
          str(rel_row))

except Exception:
    # finish() exits inside `finally`, which used to SWALLOW any crash here and
    # report "3 passed, 0 failed" (orchestrator, W4b audit) - a crash is a fail.
    import traceback
    traceback.print_exc()
    check("the probe ran to its end without an exception", False)
finally:
    finish()
