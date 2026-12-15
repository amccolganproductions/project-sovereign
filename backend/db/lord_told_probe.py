"""
lord_told_probe.py — W7a verification probe: the lord learns only by being told
(backend doors 1-6).

Checks:
  1. Fake letters (`war_deeds.record_declaration` / `learn_summons`,
     `council_engine._record_dismissal`, `dungeon.record_fate_deed`): NPC
     knowers still learn immediately via `'letter'`, while the player is sent a
     real `post_engine` letter carrying `deed_ids` (or `word.send_word` with
     the steward as bearer when no writer exists) and does not hold the deed
     until `post_api.read_letter` / `word.on_opening_delivered` runs, and then
     holds it once.
  2. Summons & Call to Arms (`war_engine._send_summons` and
     `alliances._arrive_call`): the letter reaching the lord carries
     `war_deeds.deed_id_of(war_id)` in `deed_ids`; the lord does not hold
     `declared_war` at send/arrival time, and holds it once after
     `post_api.read_letter`.
  3. Officer reports (`officer_missions` `embassy` and `spy_on_realm`): still
     settle on `due_day` (realm knowledge, skill, bonus, figures), and queue
     `word.send_word` with the officer as bearer and the verbatim fact strings.
  4. Dungeon search (`dungeon.search`): the captor learns `escape_attempt` via
     `'told'` (not `'saw'`), with no `word.send_word`.
  5. Press (`deeds.press`): chains `abettors_of` only for complicity deeds the
     presser already knows; an unknown accomplice is not charged.
  6. `span_pursuits._record_span_deed` and `finance_audit.resolve_audits`:
     NPC learners still learn immediately; when the player is taught with no
     teller, it routes through `word.send_word` with the right bearer and
     `deed_id`, and the lord holds the deed only once `word.on_opening_delivered`
     runs.

    backend\\.venv\\Scripts\\python.exe backend\\db\\lord_told_probe.py
"""
import datetime
import json
import os
import sys
import tempfile
import traceback

_BACKEND = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
if _BACKEND not in sys.path:
    sys.path.insert(0, _BACKEND)
os.environ.setdefault("SOVEREIGN_NO_LLM", "1")

from db import probe_harness as ph  # noqa: E402

PASSED = []
FAILED = []


def check(name, cond, detail=""):
    (PASSED if cond else FAILED).append(name)
    print(("PASS " if cond else "FAIL ") + name
          + (f"  [{detail}]" if detail and not cond else ""), flush=True)


def _detail(conn, ev_id):
    r = ph.rows(conn, "MATCH (e:EventNode {id: $id}) RETURN e.detail",
                {"id": ev_id})
    if not r:
        return {}
    try:
        return json.loads(r[0][0] or "{}")
    except (TypeError, ValueError):
        return {}


def _edge_count(conn, cid, did):
    r = ph.rows(
        conn,
        "MATCH (c:Character {id: $c})-[r:KNOWS_DEED]->(d:Deed {id: $d}) "
        "RETURN count(r)",
        {"c": cid, "d": did})
    return int(r[0][0]) if r else 0


def _clear_known(conn, cid, did):
    conn.execute(
        "MATCH (c:Character {id: $c})-[r:KNOWS_DEED]->(d:Deed {id: $d}) "
        "DELETE r",
        {"c": cid, "d": did})


def _find_deed_letter(conn, pe, pid, did):
    for l in pe.all_letters(conn):
        if l.get("recipient_cid") == pid and did in (l.get("deed_ids") or []):
            return l
    return None


def _find_word_event(conn, *, deed_id="", kind=""):
    rows = ph.rows(
        conn,
        "MATCH (e:EventNode) WHERE e.type = 'word' "
        "RETURN e.id, e.detail ORDER BY e.abs_minute DESC, e.id DESC")
    for eid, det_s in rows:
        try:
            det = json.loads(det_s or "{}")
        except (TypeError, ValueError):
            continue
        w = det.get("word") or {}
        if deed_id and w.get("deed_id") != deed_id:
            continue
        if kind and w.get("kind") != kind:
            continue
        return eid, w
    return None, {}


def _deliver_word(conn, word, de, seat, ev_id, bearer_cid):
    """Stage the walk-up beat carrying `ev_id` and drive
    `word.on_opening_delivered` so the bearer speaks the word to the lord."""
    now_min = de.now_abs(conn)
    beat_id = f"beat_probe_{ev_id}"
    conn.execute("MATCH (e:EventNode {id: $id}) DELETE e", {"id": beat_id})
    conn.execute(
        "CREATE (e:EventNode {id: $id, description: 'word approach', "
        "type: 'approach', fort_id: $fort, room_id: '', room_name: '', "
        "subject_id: $subj, target_id: '', thread_id: '', "
        "template_key: 'approach_beat', state: 'occurred', juiciness: 1, "
        "is_public: false, abs_minute: $abs, duration_min: 5, "
        "created_date: $day, rumor_t0: 0, detail: $detail})",
        {"id": beat_id, "fort": seat or "", "subj": bearer_cid,
         "abs": int(now_min),
         "day": datetime.date.fromordinal(max(1, int(now_min) // 1440)),
         "detail": json.dumps({"flags": {"word": [ev_id]}})})
    with word._LOCK:
        word._carrying[bearer_cid] = {
            "ev_ids": [ev_id], "place": seat or "",
            "min": int(now_min), "tick": 0,
        }
    return word.on_opening_delivered(conn, bearer_cid, "(the bearer's own words)")


def run():
    from db import (
        alliances,
        council_engine,
        deeds,
        diplomacy as dp,
        drama_engine as de,
        dungeon,
        finance_audit as fa,
        finance_engine as fe,
        officer_missions as om,
        post_engine as pe,
        realm_knowledge as rk,
        skills,
        span_pursuits as sp,
        war_deeds,
        war_engine as we,
        word,
    )
    import justice_api
    import player_api
    import post_api

    src = ph.resolve_src_db(_BACKEND)
    base = os.environ.get("SOVEREIGN_PROBE_WORK_DIR") or tempfile.mkdtemp(
        prefix="lord_told_probe_")
    print(f"source world: {src}")
    db = conn = None
    try:
        dst = ph.fresh_world(os.path.join(base, "lord_told_tmp"), src, "lordtold")
        db, conn = ph.open_world(dst)
        player_api._conn = conn
        post_api.configure(conn)
        justice_api.configure(conn)
        ph.wire(conn)
        de.ensure_schema(conn)
        pe.ensure_schema(conn)
        dp.ensure_schema(conn)
        alliances.ensure_schema(conn)
        dungeon.ensure_schema(conn)
        rk.ensure_schema(conn)
        deeds.configure(conn)
        we.configure(conn)

        pid, seat = ph.world_ids(conn)
        check("world: player and seat present", bool(pid and seat))
        if not pid or not seat:
            return
        today = ph.rows(conn, "MATCH (g:GameState) RETURN g.current_date")[0][0]
        day_ord = today.toordinal()
        ph.set_clock(conn, 10 * 60)

        t_rows = ph.rows(
            conn,
            "MATCH (c:Character)-[:HOLDS_TITLE]->(t:TitleNode) "
            "WHERE c.id <> $p AND NOT coalesce(c.is_dead, false) "
            "RETURN t.id, t.name, c.id ORDER BY t.id LIMIT 6",
            {"p": pid})
        check("world: foreign titled rulers present", len(t_rows) >= 3)
        if len(t_rows) < 3:
            return
        atk_t, atk_tname, atk_c = t_rows[0]
        def_t, def_tname, def_c = t_rows[1]
        ally_t, ally_tname, ally_c = t_rows[2]

        # ------------------------------------------------------------------
        # 1. FAKE LETTERS: war_deeds, council_engine, dungeon.record_fate_deed
        # ------------------------------------------------------------------
        print("\n--- 1. Fake letters -> real letters / steward word ---")
        war1_id = "war_lt_decl1"
        w1_det = {"atk_name": atk_tname, "def_name": def_tname,
                  "cb_name": "a border raid"}
        # Give both the player and an NPC a claim on def_t so both are in
        # knowers_of(conn, ctx, war, atk, dfn).
        npc_knower = ally_c
        for claimer in (pid, npc_knower):
            conn.execute(
                "MATCH (c:Character {id: $c}), (t:TitleNode {id: $t}) "
                "CREATE (c)-[:CLAIM_ON {kind: 'succession', since_day: $d, "
                "expires_day: 0}]->(t)",
                {"c": claimer, "t": def_t, "d": day_ord})
        conn.execute(
            "CREATE (:WarNode {id: $id, cb: 'cb_border_raid', "
            "attacker_title: $atk, defender_title: $def, goal_title: $def, "
            "claimant_cid: '', started_day: $d, ended_day: 0, "
            "status: 'raging', outcome: '', score: 0, tier: 'B', "
            "holy: false, detail: $det, private: false})",
            {"id": war1_id, "atk": atk_t, "def": def_t, "d": day_ord,
             "det": json.dumps(w1_det)})
        ctx1 = we.WarContext(conn, day_ord)
        did1 = war_deeds.record_declaration(conn, ctx1, war1_id)
        check("1a record_declaration: NPC knower learns immediately via 'letter'",
              deeds.via_of(conn, npc_knower, did1) == "letter",
              str(deeds.via_of(conn, npc_knower, did1)))
        check("1a record_declaration: lord does NOT hold deed before reading letter",
              deeds.via_of(conn, pid, did1) == "",
              str(deeds.via_of(conn, pid, did1)))
        ltr1 = _find_deed_letter(conn, pe, pid, did1)
        check("1a record_declaration: real letter carrying deed_ids minted from declaring ruler",
              ltr1 is not None and ltr1.get("sender_cid") == atk_c,
              str(ltr1))
        # W7c R1: a party to the deed (here: named its beneficiary) does not
        # see it in his Deeds window until he is told - only the world-gen
        # past rides on a role alone.
        import deeds_api
        conn.execute(
            "MATCH (c:Character {id: $c}), (d:Deed {id: $d}) "
            "CREATE (c)-[:INVOLVED_IN {role: 'beneficiary', text: '', seq: -1}]->(d)",
            {"c": pid, "d": did1})
        check("1a R1: a party untold does not see the deed in his Deeds window",
              did1 not in deeds_api._entries(conn, pid, only=[did1]),
              str(list(deeds_api._entries(conn, pid, only=[did1]))))
        if ltr1:
            pe._give_item(conn, ltr1["id"], pid)
            post_api.read_letter(ltr1["id"])
            check("1a record_declaration: reading letter teaches lord once via 'letter'",
                  deeds.via_of(conn, pid, did1) == "letter"
                  and _edge_count(conn, pid, did1) == 1)
            check("1a R1: once he has read it, the deed is in his Deeds window",
                  did1 in deeds_api._entries(conn, pid, only=[did1]))

        # 1b. war_deeds.learn_summons (player vs NPC, plus steward fallback)
        war1b_id = "war_lt_decl1b"
        conn.execute(
            "CREATE (:WarNode {id: $id, cb: 'cb_border_raid', "
            "attacker_title: $atk, defender_title: $def, goal_title: $def, "
            "claimant_cid: '', started_day: $d, ended_day: 0, "
            "status: 'raging', outcome: '', score: 0, tier: 'A', "
            "holy: false, detail: $det, private: false})",
            {"id": war1b_id, "atk": atk_t, "def": def_t, "d": day_ord,
             "det": json.dumps(w1_det)})
        war_deeds.learn_summons(conn, war1b_id, npc_knower, day_ord, sender=atk_c)
        did1b = war_deeds.deed_id_of(war1b_id)
        check("1b learn_summons: NPC learns immediately via 'letter'",
              deeds.via_of(conn, npc_knower, did1b) == "letter")
        war_deeds.learn_summons(conn, war1b_id, pid, day_ord, sender=atk_c)
        check("1b learn_summons: lord does NOT hold deed before reading letter",
              deeds.via_of(conn, pid, did1b) == "")
        ltr1b = _find_deed_letter(conn, pe, pid, did1b)
        check("1b learn_summons: real letter carrying deed_ids minted",
              ltr1b is not None and ltr1b.get("sender_cid") == atk_c,
              str(ltr1b))
        if ltr1b:
            pe._give_item(conn, ltr1b["id"], pid)
            post_api.read_letter(ltr1b["id"])
            check("1b learn_summons: reading letter teaches lord once via 'letter'",
                  deeds.via_of(conn, pid, did1b) == "letter"
                  and _edge_count(conn, pid, did1b) == 1)

        # 1c. council_engine._record_dismissal
        dismissed_cid = def_c
        # Make both player and npc_knower rivals of dismissed_cid so both are
        # in _dismissal_knowers(conn, dismissed_cid).
        for k_cid in (pid, npc_knower):
            conn.execute(
                "MATCH (a:Character {id: $a}), (b:Character {id: $b}) "
                "CREATE (a)-[:IS_RIVAL]->(b)",
                {"a": k_cid, "b": dismissed_cid})
        did_dis, _riv = council_engine._record_dismissal(
            conn, atk_c, dismissed_cid, "marshal", day_ord)
        check("1c _record_dismissal: NPC knower learns immediately via 'letter'",
              deeds.via_of(conn, npc_knower, did_dis) == "letter")
        check("1c _record_dismissal: lord does NOT hold deed before reading letter",
              deeds.via_of(conn, pid, did_dis) == "")
        ltr_dis = _find_deed_letter(conn, pe, pid, did_dis)
        check("1c _record_dismissal: real letter carrying deed_ids minted from ruler",
              ltr_dis is not None and ltr_dis.get("sender_cid") == atk_c,
              str(ltr_dis))
        if ltr_dis:
            pe._give_item(conn, ltr_dis["id"], pid)
            post_api.read_letter(ltr_dis["id"])
            check("1c _record_dismissal: reading letter teaches lord once via 'letter'",
                  deeds.via_of(conn, pid, did_dis) == "letter"
                  and _edge_count(conn, pid, did_dis) == 1)

        # Also check no-writer fallback on _record_dismissal -> word.send_word with steward
        did_dis_nw, _ = council_engine._record_dismissal(
            conn, "", dismissed_cid, "chancellor", day_ord + 1)
        check("1c fallback (no writer): lord does NOT hold deed before steward speaks",
              deeds.via_of(conn, pid, did_dis_nw) == "")
        ev_nw, w_nw = _find_word_event(conn, deed_id=did_dis_nw)
        stw = word.steward_of(conn, seat)
        check("1c fallback (no writer): word.send_word queued with steward as bearer",
              bool(ev_nw) and w_nw.get("bearer") == stw, str(w_nw))
        if ev_nw and stw:
            delivered_nw = _deliver_word(conn, word, de, seat, ev_nw, stw)
            check("1c fallback (no writer): word.on_opening_delivered teaches lord once",
                  delivered_nw is True
                  and deeds.via_of(conn, pid, did_dis_nw) == "told"
                  and _edge_count(conn, pid, did_dis_nw) == 1)

        # 1d. dungeon.record_fate_deed
        # Make player close kin (parent) of dismissed_cid and npc_knower a
        # rival ruler so both are in dungeon._knowers.
        conn.execute(
            "MATCH (a:Character {id: $a}), (b:Character {id: $b}) "
            "CREATE (a)-[:IS_PARENT_OF]->(b)",
            {"a": pid, "b": dismissed_cid})
        did_fate = dungeon.record_fate_deed(
            conn, "prisoner_released", atk_c, dismissed_cid,
            {"cause": "war", "captor": atk_c}, day_ord)
        check("1d dungeon.record_fate_deed: NPC knower learns immediately via 'letter'",
              deeds.via_of(conn, npc_knower, did_fate) == "letter")
        check("1d dungeon.record_fate_deed: lord does NOT hold deed before reading letter",
              deeds.via_of(conn, pid, did_fate) == "")
        ltr_fate = _find_deed_letter(conn, pe, pid, did_fate)
        check("1d dungeon.record_fate_deed: real letter carrying deed_ids minted from captor/gaoler",
              ltr_fate is not None and ltr_fate.get("sender_cid") == atk_c,
              str(ltr_fate))
        if ltr_fate:
            pe._give_item(conn, ltr_fate["id"], pid)
            post_api.read_letter(ltr_fate["id"])
            check("1d dungeon.record_fate_deed: reading letter teaches lord once via 'letter'",
                  deeds.via_of(conn, pid, did_fate) == "letter"
                  and _edge_count(conn, pid, did_fate) == 1)
        conn.execute(
            "MATCH (a:Character {id: $a})-[r:IS_PARENT_OF]->(b:Character {id: $b}) "
            "DELETE r",
            {"a": pid, "b": dismissed_cid})

        # ------------------------------------------------------------------
        # 2. SUMMONS / CALL TO ARMS: war_engine._send_summons & alliances._arrive_call
        # ------------------------------------------------------------------
        print("\n--- 2. Summons and Call to Arms carry declared_war deed_id ---")
        from db import lieges
        my_tid = lieges.top_title(conn, pid)
        if not my_tid:
            p_trows = ph.rows(
                conn,
                "MATCH (c:Character {id: $p})-[:HOLDS_TITLE]->(t:TitleNode) "
                "RETURN t.id ORDER BY t.id LIMIT 1",
                {"p": pid})
            my_tid = p_trows[0][0] if p_trows else ""
        # Ensure my_tid (the player's TOP title, never a demesne county under his
        # own duchy) has an NPC liege so _player_side sees him as a summoned vassal.
        we._EVAL_CACHE.clear()
        ctx_pre = we.WarContext(conn, day_ord)
        liege_rows = ph.rows(
            conn,
            "MATCH (t:TitleNode {id: $t})-[:DE_FACTO_VASSAL_OF]->(l:TitleNode) "
            "RETURN l.id ORDER BY l.id LIMIT 1",
            {"t": my_tid})
        created_vassal = False
        if liege_rows and ctx_pre.ruler_of(liege_rows[0][0]) not in ("", None, pid):
            liege_tid = liege_rows[0][0]
        else:
            liege_tid = next(
                (ctx_pre.realm_top(tid_) for tid_, _tn, _rc in t_rows
                 if ctx_pre.ruler_of(ctx_pre.realm_top(tid_)) not in ("", None, pid)),
                atk_t,
            )
            conn.execute(
                "MATCH (t:TitleNode {id: $t}), (l:TitleNode {id: $l}) "
                "CREATE (t)-[:DE_FACTO_VASSAL_OF]->(l)",
                {"t": my_tid, "l": liege_tid})
            created_vassal = True
        we._EVAL_CACHE.clear()
        ctx2 = we.WarContext(conn, day_ord)
        liege_members = set(ctx2.members(liege_tid))
        liege_ruler = ctx2.ruler_of(liege_tid)
        liege_name_rows = ph.rows(
            conn, "MATCH (t:TitleNode {id: $t}) RETURN t.name", {"t": liege_tid})
        liege_tname = liege_name_rows[0][0] if liege_name_rows else atk_tname
        def2_t, def2_tname = next(
            ((tid_, tname_) for tid_, tname_, rc_ in ph.rows(
                conn,
                "MATCH (c:Character)-[:HOLDS_TITLE]->(t:TitleNode) "
                "WHERE c.id <> $p AND NOT coalesce(c.is_dead, false) "
                "RETURN t.id, t.name, c.id ORDER BY t.id",
                {"p": pid})
             if tid_ not in liege_members and rc_ not in (pid, liege_ruler)),
            (def_t, def_tname),
        )
        ph.set_clock(conn, 10 * 60 + 7)
        war2_id = "war_lt_summons2"
        w2_det = {"atk_name": liege_tname, "def_name": def2_tname,
                  "cb_name": "a border raid"}
        conn.execute(
            "CREATE (:WarNode {id: $id, cb: 'cb_border_raid', "
            "attacker_title: $atk, defender_title: $def, goal_title: $def, "
            "claimant_cid: '', started_day: $d, ended_day: 0, "
            "status: 'raging', outcome: '', score: 0, tier: 'A', "
            "holy: false, detail: $det, private: false})",
            {"id": war2_id, "atk": liege_tid, "def": def2_t, "d": day_ord,
             "det": json.dumps(w2_det)})
        war2_dict = {"id": war2_id, "tier": "A", "detail": json.dumps(w2_det),
                     "started_day": day_ord, "attacker_title": liege_tid,
                     "defender_title": def2_t}
        we._send_summons(conn, war2_dict, day_ord, "declare")
        did2 = war_deeds.deed_id_of(war2_id)
        check("2a _send_summons: lord does NOT hold declared_war at send time",
              deeds.via_of(conn, pid, did2) == "")
        s_row = ph.rows(conn, "MATCH (w:WarNode {id: $id}) RETURN w.detail",
                        {"id": war2_id})
        s_det = json.loads(s_row[0][0] or "{}") if s_row else {}
        s_lid = (s_det.get("summons") or {}).get("letter") or ""
        s_ltr = pe.load_letter(conn, s_lid) if s_lid else None
        check("2a _send_summons: summons letter carries declared_war deed_id",
              s_ltr is not None and did2 in (s_ltr.get("deed_ids") or []),
              str(s_ltr))
        if s_lid:
            pe._give_item(conn, s_lid, pid)
            post_api.read_letter(s_lid)
            check("2a _send_summons: reading summons letter teaches declared_war once",
                  deeds.via_of(conn, pid, did2) == "letter"
                  and _edge_count(conn, pid, did2) == 1)
        conn.execute("MATCH (w:WarNode {id: $id}) DELETE w", {"id": war2_id})
        if created_vassal:
            conn.execute(
                "MATCH (t:TitleNode {id: $t})-[r:DE_FACTO_VASSAL_OF]->"
                "(l:TitleNode {id: $l}) DELETE r",
                {"t": my_tid, "l": liege_tid})
        we._EVAL_CACHE.clear()

        # 2b. alliances._arrive_call
        war2b_id = "war_lt_call2b"
        conn.execute(
            "CREATE (:WarNode {id: $id, cb: 'cb_border_raid', "
            "attacker_title: $atk, defender_title: $def, goal_title: $def, "
            "claimant_cid: '', started_day: $d, ended_day: 0, "
            "status: 'raging', outcome: '', score: 0, tier: 'A', "
            "holy: false, detail: $det, private: false})",
            {"id": war2b_id, "atk": atk_t, "def": def_t, "d": day_ord,
             "det": json.dumps(w1_det)})
        al_st = alliances.load_state(conn)
        call_id = "call_lt_probe"
        al_st["calls"][call_id] = {
            "id": call_id, "war_id": war2b_id, "side": "attacker",
            "caller_top": atk_t, "ally_top": my_tid, "inst_id": "inst_lt_call",
            "day": day_ord, "state": "riding", "ai": True,
        }
        alliances.save_state(conn, al_st)
        inst_call = {
            "id": "inst_lt_call", "kind": "call_to_arms",
            "from_cid": atk_c, "to_cid": pid,
            "from_title": atk_t, "to_title": my_tid,
            "sent_day": day_ord, "arrive_day": day_ord + 1,
            "state": "riding", "letter_id": "",
            "payload": {"call_id": call_id, "war_id": war2b_id,
                        "side": "attacker", "caller_tid": atk_t,
                        "ally_tid": my_tid, "ask": True, "cover": ""},
        }
        dp_st = dp.load_state(conn)
        dp_st["instruments"]["inst_lt_call"] = inst_call
        dp.save_state(conn, dp_st)
        # The game's own path: diplomacy._arrive runs the kind's hook, which
        # returns the descriptor; dp._mint (the one door) makes the letter.
        dp_st = dp.load_state(conn)
        arr_descs = dp._arrive(conn, dp_st, dp_st["instruments"]["inst_lt_call"],
                               day_ord + 1)
        dp.save_state(conn, dp_st)
        call_lid = ""
        for d_ in arr_descs:
            call_lid = dp._mint(conn, d_) or call_lid
        did2b = war_deeds.deed_id_of(war2b_id)
        check("2b _arrive_call: lord does NOT hold declared_war on arrival before reading",
              deeds.via_of(conn, pid, did2b) == "")
        call_ltr = pe.load_letter(conn, call_lid) if call_lid else None
        check("2b _arrive_call: call_to_arms letter carries declared_war deed_id",
              call_ltr is not None and did2b in (call_ltr.get("deed_ids") or []),
              str((arr_descs, call_ltr)))
        if call_lid:
            pe._give_item(conn, call_lid, pid)
            post_api.read_letter(call_lid)
            check("2b _arrive_call: reading call_to_arms letter teaches declared_war once",
                  deeds.via_of(conn, pid, did2b) == "letter"
                  and _edge_count(conn, pid, did2b) == 1)
        conn.execute("MATCH (w:WarNode {id: $id}) DELETE w", {"id": war2b_id})

        # ------------------------------------------------------------------
        # 3. OFFICER REPORTS: embassy and spy_on_realm settle on due_day + send_word
        # ------------------------------------------------------------------
        print("\n--- 3. Officer reports: embassy and spy_on_realm ---")
        chan = om.seat_holder(conn, pid, "chancellor") or ally_c
        spy = om.seat_holder(conn, pid, "spymaster") or atk_c
        # Sections 1-2 left their fixture wars raging against def_t; where the player's liege
        # leads one (blackwatergard) his realm is AT WAR with the envoy's court and the gates
        # are shut by design. End them: section 3 tests an envoy received in peace.
        conn.execute("MATCH (w:WarNode) WHERE w.id IN $ids SET w.status = 'ended', w.ended_day = $d",
                     {"ids": [war1_id, war1b_id, war2_id, war2b_id], "d": day_ord})
        g_om = om._graph(conn)
        realm_name = om._title_name(g_om, def_t)
        real_contest = om.contest
        om.contest = lambda conn_, m_, state=None, g_=None: {
            "p": 0.99, "disc": 0.0, "betray": False, "skill": 14}
        try:
            f_st = fe._load_state(conn)
            m_emb = {
                "id": "mis_lt_embassy", "kind": "embassy",
                "owner_pid": pid, "title_id": my_tid, "target_tid": def_t,
                "target_cid": def_c, "officer_cid": chan,
                "started_day": day_ord, "arrive_day": day_ord + 1,
                "due_day": day_ord + 5, "state": "running", "travel": True,
                "physical": False, "road_built": False, "road_days": 1,
            }
            out_emb = om._resolve_travel(conn, f_st, m_emb, g_om, day_ord + 5, pid)
            check("3a embassy settles on due_day (done, realm known, skill, bonus)",
                  out_emb == "done"
                  and rk.tier_of(conn, pid, def_t, day_ord + 10) >= rk.KNOWN
                  and skills.knows_skill(conn, pid, def_c, "diplomacy")
                  and dp.embassy_bonus(conn, pid, def_t, day_ord + 6) > 0,
                  str(out_emb))
            ev_emb, w_emb = _find_word_event(conn, kind="embassy")
            exp_emb_fact = (f"Your envoy is back from {realm_name}, "
                            f"with word of how things stand there.")
            check("3a embassy queues word.send_word with officer as bearer and verbatim fact",
                  bool(ev_emb) and w_emb.get("bearer") == chan
                  and w_emb.get("facts") == [exp_emb_fact],
                  str(w_emb))
            if ev_emb:
                check("3a embassy word delivered via word.on_opening_delivered",
                      _deliver_word(conn, word, de, seat, ev_emb, chan) is True)

            m_spy = {
                "id": "mis_lt_spy", "kind": "spy_on_realm",
                "owner_pid": pid, "title_id": my_tid, "target_tid": def_t,
                "target_cid": def_c, "officer_cid": spy,
                "started_day": day_ord, "arrive_day": day_ord + 1,
                "due_day": day_ord + 6, "state": "running", "travel": True,
                "physical": False, "road_built": False, "road_days": 1,
            }
            out_spy = om._resolve_travel(conn, f_st, m_spy, g_om, day_ord + 6, pid)
            rep_spy = rk.report_of(conn, pid, def_t, day_ord + 6)
            check("3b spy_on_realm settles on due_day (done, figures report, skills)",
                  out_spy == "done" and rep_spy is not None
                  and skills.knows_skill(conn, pid, def_c, "intrigue")
                  and skills.knows_skill(conn, pid, def_c, "martial"),
                  str((out_spy, bool(rep_spy))))
            ev_spy, w_spy = _find_word_event(conn, kind="spy_on_realm")
            exp_spy_fact = (f"Your spymaster is back from {realm_name}, "
                            f"with what he learned there.")
            check("3b spy_on_realm queues word.send_word with officer as bearer and verbatim fact",
                  bool(ev_spy) and w_spy.get("bearer") == spy
                  and w_spy.get("facts") == [exp_spy_fact],
                  str(w_spy))
            if ev_spy:
                check("3b spy_on_realm word delivered via word.on_opening_delivered",
                      _deliver_word(conn, word, de, seat, ev_spy, spy) is True)
        finally:
            om.contest = real_contest

        # ------------------------------------------------------------------
        # 4. DUNGEON SEARCH: captor learns escape_attempt via 'told' (not 'saw')
        # ------------------------------------------------------------------
        print("\n--- 4. Dungeon search teaches escape_attempt via 'told' ---")
        from db import rider_fog
        cap_county = rider_fog._county_of_place(conn, seat) or ""
        esc_prisoner = ally_c
        dungeon.capture(conn, esc_prisoner, my_tid, day_ord, "war")
        esc_id = dungeon.escape(conn, esc_prisoner, day_ord, "lock", "")
        real_ec, real_so = dungeon._escapee_county, dungeon.search_odds
        try:
            dungeon._escapee_county = lambda *a, **k: cap_county
            dungeon.search_odds = lambda *a, **k: 1.0
            s_res = dungeon.search(conn, esc_id, day_ord + 1)
        finally:
            dungeon._escapee_county, dungeon.search_odds = real_ec, real_so
        esc_did = dungeon._deed_id("escape_attempt", esc_prisoner, day_ord)
        ev_esc, _ = _find_word_event(conn, deed_id=esc_did)
        check("4 dungeon.search: captor learns escape_attempt via 'told' (not 'saw') and no word.send_word",
              s_res.get("found") is True
              and deeds.via_of(conn, pid, esc_did) == "told"
              and ev_esc is None,
              str((s_res, deeds.via_of(conn, pid, esc_did), ev_esc)))
        dungeon.release(conn, esc_prisoner, "probe", day_ord + 1)

        # ------------------------------------------------------------------
        # 5. PRESS: abettors_of chains only known complicity deeds
        # ------------------------------------------------------------------
        print("\n--- 5. deeds.press chains only known complicity deeds ---")
        commoners = [r[0] for r in ph.rows(
            conn,
            "MATCH (c:Character) WHERE NOT coalesce(c.is_dead, false) "
            "AND NOT coalesce(c.is_placeholder, false) "
            "AND NOT 'Player' IN c.roles "
            "AND coalesce(c.is_noble, false) = false "
            "RETURN c.id ORDER BY c.id LIMIT 6")]
        check("5 world: enough commoners for complicity test", len(commoners) >= 4)
        if len(commoners) >= 4:
            lover_a, lover_b, abt_known, abt_unknown = commoners[:4]
            affair_id = deeds.record(
                conn, "intimacy", lover_a, partner_ids=[lover_b],
                place_id=seat, fort_id=seat, minute=de.now_abs(conn),
                facts=["adultery"], ongoing=True,
                crime_key="adultery", forum="church",
                deed_id="deed_affair_lt_probe")
            occ_id = deeds.record(
                conn, "intimacy", lover_a, partner_ids=[lover_b],
                place_id=seat, fort_id=seat, minute=de.now_abs(conn),
                facts=["adultery"], part_of=affair_id,
                crime_key="adultery", forum="church",
                deed_id="deed_occ_lt_probe")
            comp_known = deeds.abet(conn, abt_known, occ_id, de.now_abs(conn))
            comp_unknown = deeds.abet(conn, abt_unknown, occ_id, de.now_abs(conn))
            deeds.learn(conn, pid, affair_id, "saw", de.now_abs(conn), queue=False)
            deeds.learn(conn, pid, comp_known, "told", de.now_abs(conn), queue=False)
            _clear_known(conn, pid, comp_unknown)
            main_case = deeds.press(conn, pid, affair_id, de.now_abs(conn))
            known_cases = ph.rows(
                conn, "MATCH (k:CaseNode) WHERE k.deed_id = $d RETURN k.id",
                {"d": comp_known})
            unknown_cases = ph.rows(
                conn, "MATCH (k:CaseNode) WHERE k.deed_id = $d RETURN k.id",
                {"d": comp_unknown})
            check("5 deeds.press: charges known abettor and does NOT charge unknown abettor",
                  bool(main_case) and len(known_cases) == 1
                  and len(unknown_cases) == 0
                  and deeds.via_of(conn, pid, comp_unknown) == "",
                  str((main_case, known_cases, unknown_cases)))

        # ------------------------------------------------------------------
        # 6. span_pursuits._record_span_deed and finance_audit.resolve_audits
        # ------------------------------------------------------------------
        print("\n--- 6. span_pursuits and finance_audit ---")
        if len(commoners) >= 3:
            sp_actor, sp_npc_victim, sp_witness = commoners[:3]
            did_sp_npc = sp._record_span_deed(
                conn, "slander", sp_actor, victim_id=sp_npc_victim,
                fort_id=seat, now_min=de.now_abs(conn),
                text="Caught speaking against a member of the household.",
                witnesses=(sp_witness,))
            check("6a _record_span_deed: NPC victim learns immediately via 'told'",
                  bool(did_sp_npc)
                  and deeds.via_of(conn, sp_npc_victim, did_sp_npc) == "told")
            did_sp_lord = sp._record_span_deed(
                conn, "slander", sp_actor, victim_id=pid,
                fort_id=seat, now_min=de.now_abs(conn) + 1,
                text="Caught speaking against a member of the household.",
                witnesses=(sp_witness,))
            check("6a _record_span_deed: lord victim does NOT hold deed before word is spoken",
                  bool(did_sp_lord) and deeds.via_of(conn, pid, did_sp_lord) == "")
            ev_sp, w_sp = _find_word_event(conn, deed_id=did_sp_lord)
            check("6a _record_span_deed: queues word.send_word with witness as bearer and deed_id",
                  bool(ev_sp) and w_sp.get("bearer") == sp_witness
                  and w_sp.get("deed_id") == did_sp_lord,
                  str(w_sp))
            if ev_sp:
                delivered_sp = _deliver_word(conn, word, de, seat, ev_sp, sp_witness)
                check("6a _record_span_deed: word.on_opening_delivered teaches lord once via 'told'",
                      delivered_sp is True
                      and deeds.via_of(conn, pid, did_sp_lord) == "told"
                      and _edge_count(conn, pid, did_sp_lord) == 1)

        # 6b. finance_audit.resolve_audits (NPC lord vs player lord)
        stw_cid = word.steward_of(conn, seat) or commoners[0]
        # NPC audit first. record_skim_deed(conn, state, title_id, flag,
        # day_ord, lord_cid, fort_id, county_id); resolve_audits(conn, state,
        # day_ord, h01) with h01 a callable roll (-1.0 always beats p).
        flag_npc = {"cid": stw_cid, "pence": 120, "month_key": "1066-lt-npc"}
        did_aud_npc = fa.record_skim_deed(
            conn, {}, def_t, flag_npc, day_ord - 5, def_c, seat, "")
        st_aud_npc = {
            "steward": {def_t: {"cid": stw_cid}},
            "audit": {def_t: {
                "title_id": def_t, "lord": def_c,
                "by": atk_c, "started_day": day_ord - 4, "due_day": day_ord,
            }},
        }
        res_npc = fa.resolve_audits(conn, st_aud_npc, day_ord, lambda k: -1.0)
        check("6b resolve_audits: NPC lord learns embezzlement immediately via 'evidence'",
              bool(did_aud_npc) and bool(res_npc) and did_aud_npc in res_npc[0]["found"]
              and deeds.via_of(conn, def_c, did_aud_npc) == "evidence",
              str(res_npc))

        # Player audit: the AUDITOR (chan) brings it by word, not at once.
        flag_lord = {"cid": stw_cid, "pence": 240, "month_key": "1066-lt-lord"}
        did_aud_lord = fa.record_skim_deed(
            conn, {}, my_tid, flag_lord, day_ord - 5, pid, seat, "")
        _clear_known(conn, pid, did_aud_lord)
        st_aud_lord = {
            "steward": {my_tid: {"cid": stw_cid}},
            "audit": {my_tid: {
                "title_id": my_tid, "lord": pid,
                "by": chan, "started_day": day_ord - 4, "due_day": day_ord,
            }},
        }
        res_lord = fa.resolve_audits(conn, st_aud_lord, day_ord, lambda k: -1.0)
        check("6b resolve_audits: player lord does NOT hold embezzlement before word is spoken",
              bool(did_aud_lord) and deeds.via_of(conn, pid, did_aud_lord) == "")
        ev_aud, w_aud = _find_word_event(conn, deed_id=did_aud_lord, kind="audit")
        check("6b resolve_audits: queues word.send_word with the AUDITOR as bearer and deed_id",
              bool(ev_aud) and w_aud.get("bearer") == chan
              and w_aud.get("deed_id") == did_aud_lord,
              str(w_aud))
        if ev_aud:
            delivered_aud = _deliver_word(conn, word, de, seat, ev_aud, chan)
            check("6b resolve_audits: word.on_opening_delivered teaches player lord once via 'told'",
                  delivered_aud is True
                  and deeds.via_of(conn, pid, did_aud_lord) == "told"
                  and _edge_count(conn, pid, did_aud_lord) == 1)
        # AN AUDIT'S FINDING IS PROOF (bug inbox 10-30): the auditor holds the
        # deed as 'evidence', and the lord's press names him a witness to it
        from db import matters as _mt_aud
        check("6b resolve_audits: the AUDITOR holds the deed via 'evidence'",
              deeds.via_of(conn, chan, did_aud_lord) == "evidence"
              and deeds.via_of(conn, atk_c, did_aud_npc) == "evidence",
              f"{deeds.via_of(conn, chan, did_aud_lord)!r} "
              f"{deeds.via_of(conn, atk_c, did_aud_npc)!r}")
        _wits_aud = _mt_aud.press_witnesses(conn, pid, did_aud_lord)
        check("6b resolve_audits: the lord's press names the auditor, standing 'evidence'",
              any(w["cid"] == chan and w["standing"] == "evidence"
                  for w in _wits_aud), str(_wits_aud))

        # 7. WORD OF A DEATH IS NOT WORD OF ITS KILLER (user, 10-27: "what if
        # someone is secretly murdered?"): the death deed of a killing IS the
        # murder deed; heard by word he knows she was killed, not by whom.
        victim7, killer7 = ally_c, atk_c
        now_min = de.now_abs(conn)
        did7 = deeds.record_death(conn, victim7, "slain", killer_id=killer7,
                                  minute=now_min)
        check("7 setup: a slaying records the murder as the death deed",
              bool(did7) and did7 == deeds.death_id(victim7)
              and (deeds.get(conn, did7) or {}).get("crime_key") == "murder",
              str(deeds.get(conn, did7)))
        word._learn_reported_deed(conn, pid, {"deed_id": did7}, now_min)
        check("7 the death heard by word is known 'told_unknown' (not the killer)",
              deeds.via_of(conn, pid, did7) == "told_unknown",
              str(deeds.via_of(conn, pid, did7)))
        line7 = deeds.render_known(conn, pid, deeds.get(conn, did7),
                                   "told_unknown", now_min) or ""
        k_name7 = (deeds._one(conn, "MATCH (c:Character {id: $c}) RETURN c.name",
                              {"c": killer7}) or [""])[0] or "\x00"
        check("7 his line names no killer",
              k_name7 not in line7 and line7 != "", line7)
        check("7 his line says he was TOLD, never that he saw it",
              line7.startswith("You were told") and "You saw" not in line7, line7)
        # the KIN (any soul but the killer) hear the same: told, doer unknown
        kin7 = next((c for c in (npc_knower, pid) if c and c not in (killer7, victim7)), "")
        check("7 a relative hearing of the death hears no killer either",
              bool(kin7) and deeds.heard_via(conn, did7, kin7, "told") == "told_unknown",
              str(kin7))
        import deeds_api as _da7
        check("7 his Deeds window says how: told, but not who did it",
              _da7._VIA_WORDS.get("told_unknown", "").startswith("You were told"))
        check("7 the killer hearing of his own deed keeps 'told'",
              deeds.heard_via(conn, did7, killer7, "told") == "told")
        nat7 = deeds.record(conn, "death_natural", victim7, roles={victim7: "deceased"},
                            deed_id="deed_death_probe_nat7", crime_key="",
                            teach_doers=False)
        check("7 a natural death heard by word stays 'told'",
              deeds.heard_via(conn, nat7, pid, "told") == "told", str(nat7))

    except Exception as exc:
        traceback.print_exc()
        check("probe completed without crashing", False, str(exc))
    finally:
        if conn is not None:
            ph.close_world(db, conn)

    print(f"\n{len(PASSED)} passed, {len(FAILED)} failed")
    if FAILED:
        print("FAILED: " + "; ".join(FAILED))
        sys.exit(1)


if __name__ == "__main__":
    run()
