"""Prompt truth & parley grammar probe (Epic 1 §2B — parley-prompt-law).

Pins all grammar/prompt alignment and LLM Prompt Law invariants:
  1. `eat` & `offer_drink`: real-source `can_eat` gating in deed_menu matching
     dialogue_actions (dry chamber vs bottle vs bare/stocked dining board vs venue),
     verb-fence round-trip for `eat`, and `'offer_drink'` documented in prompt.
  2. `command` rank filter: `_commander_outranks` hides `command` from commoners
     and peers, never offers the player (`c0`), and prompt states refusal & lord's
     standing-order precedence.
  3. Council `vote` & `leave_room`: `turn_schema` locks `vote` to null unless
     `division_live` (live `voting_open()`), locks `leave_room: False` during
     sittings, `DLG_COUNCIL_RULE` matches, and `thread_sched_line` suppresses
     `leave_room true` across all 4 `DYN_THREAD_SCHED_*` / `DYN_THREAD_DUTY_*`.
  4. `blackmail` & `slander`: `{target_name}`/`{pronoun}` parameterization on
     `DYN_MENU_BLACKMAIL_HOLDER` (lady lord, NPC-to-NPC, unknown fallback) +
     overheard `extorted` warning; temporary-silence/exposure sentence on target
     notes; formal `slander` crime on exposure in `rumours.py`.
  5. Parley action nuance: `touch`, `offer` (`intercourse` + one-turn feeding),
     `whisper`, `break_up`, `undress`.
  6. LLM Prompt Law & registry hygiene: pink-elephant-free `DYN_PREG_UNAWARE`,
     zero quoted sample lines in `DYN_PREG_SUSPECT_*` & `reckoning._SYSTEM`,
     zero quoted modern cliché lists in `dialogue_prompts.py`, exact slot parity
     across `ddp.REGISTRY` & `ddx.EXT_REGISTRY`, and `VOLATILE_REMINDER_CAP`
     priority bounding in `deed_menu.menu_prompt_lines`.

Run on a COPY of the world:
    backend/.venv/Scripts/python.exe backend/db/run_probes.py --probe prompt_truth_probe
"""
import datetime
import json
import os
import re
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
if not os.environ.get("SOVEREIGN_WORLD_DIR"):
    print("REFUSING to run: SOVEREIGN_WORLD_DIR unset - use run_probes.py "
          "(the live world must never be opened by a probe).")
    sys.exit(2)
os.environ.setdefault("SOVEREIGN_NO_LLM", "1")

import main  # noqa: E402
import dialogue_actions as dax  # noqa: E402
import dialogue_dynamic_ext as ddx  # noqa: E402
import dialogue_dynamic_prompts as ddp  # noqa: E402
import dialogue_prompts as dp  # noqa: E402
import move_engine  # noqa: E402
import parley_session as ps  # noqa: E402
import parley_turn  # noqa: E402
from db import (  # noqa: E402
    blackmail,
    deed_menu,
    deeds,
    drama_engine as de,
    econ,
    fresh_fixtures,
    keep_table as kt,
    lifecycle_engine as le,
    name_knowledge,
    noble_travel,
    probe_fixtures,
    reckoning,
    room_items as ri,
    rumours,
    word,
)

conn = main.conn
deeds.ensure_schema(conn)
name_knowledge.ensure_schema(conn)
blackmail.ensure_schema(conn)

PASS = 0
FAILS = []


def check(label, ok, detail=""):
    global PASS
    if ok:
        PASS += 1
        print(f"  [PASS] {label}")
    else:
        FAILS.append(label)
        print(f"  [FAIL] {label}" + (f" ({detail})" if detail else ""))


def _rows(q, p=None):
    r = conn.execute(q, p or {})
    out = []
    while r.has_next():
        out.append(r.get_next())
    return out


def _verbs(menu):
    return {
        (v.get("properties") or {}).get("verb", {}).get("const")
        for v in deed_menu.act_variants(menu)
    }


def _variant(menu, verb):
    return next(
        (v for v in deed_menu.act_variants(menu)
         if (v.get("properties") or {}).get("verb", {}).get("const") == verb),
        None,
    )


def _set_barn(fort_id, grain=0.0, ale=0.0, wine=0.0):
    with econ.ECON_LOCK:
        st = econ.load(conn)
        b = econ.barn(st, fort_id)
        b.clear()
        if grain > 0:
            b["grain_sack"] = float(grain)
        if ale > 0:
            b["ale_cask"] = float(ale)
        if wine > 0:
            b["wine_cask"] = float(wine)
        econ.sync_larder(conn, st, fort_id)
        econ.save(conn, st)


def _mint_soul(cid, name, *, noble=False, roles=(), gender="Male", dob="1036-01-01", home=None):
    if _rows("MATCH (c:Character {id: $c}) RETURN c.id", {"c": cid}):
        return
    probe_fixtures.create_cypher(
        conn,
        "CREATE (c:Character {id: $id, name: $n, gold: 100, roles: $r, council_of: '', "
        "visible_traits: [], hidden_traits: [], is_noble: $nb, is_dead: false, "
        "is_placeholder: false, gender: $g, dob: date($dob), home_id: $h})",
        {"id": cid, "n": name, "r": list(roles), "nb": bool(noble),
         "g": gender, "dob": dob, "h": str(home or "")},
    )


def _mint_loc(lid, name, ltype, blob, parent=None):
    if _rows("MATCH (l:LocationNode {id: $id}) RETURN l.id", {"id": lid}):
        return
    probe_fixtures.create_cypher(
        conn,
        "CREATE (l:LocationNode {id: $id, name: $n, type: $t, x: 0.0, y: 0.0, "
        "elevation: 0.0, local_x: 0.0, local_y: 0.0, width: 10.0, height: 10.0, "
        "z_level: 0, polygon: '[]', footprint: '', visual_buildings: '', "
        "visual_roads: '', blob: $b})",
        {"id": lid, "n": name, "t": ltype, "b": json.dumps(blob)},
    )
    if parent:
        conn.execute(
            "MATCH (p:LocationNode {id: $p}), (c:LocationNode {id: $c}) "
            "CREATE (p)-[:CONTAINS]->(c)",
            {"p": parent, "c": lid},
        )


def main_probe():
    fresh_fixtures.materialize_player_fort(conn)
    now = de.now_abs(conn)
    pid = _rows("MATCH (c:Character) WHERE 'Player' IN c.roles RETURN c.id ORDER BY c.id LIMIT 1")[0][0]
    fort_id = noble_travel._fort_of(pid)
    assert fort_id, "player has no home fort"

    # Synthetic rooms under player's fort: dry chamber + dining hall + tavern venue
    keep_rows = _rows(
        "MATCH (f:LocationNode {id: $f})-[:CONTAINS]->(s:LocationNode) "
        "WHERE s.type = 'Structure' RETURN s.id, s.name ORDER BY s.id",
        {"f": fort_id},
    )
    keep_id = next((r[0] for r in keep_rows if "Keep" in (r[1] or "")), keep_rows[0][0])
    ch_room = "ptp_chamber"
    hall_room = "ptp_great_hall"
    tav_struct = "ptp_tavern_s"
    tav_room = "ptp_tavern_r"
    _mint_loc(ch_room, "Solar Chamber", "Room", {"room_role": "bedroom"}, parent=keep_id)
    _mint_loc(hall_room, "Great Hall", "Room", {"room_role": "great_hall"}, parent=keep_id)
    _mint_loc(tav_struct, "The Red Stag Inn", "Structure", {"charter_subcategory": "inn"}, parent=fort_id)
    _mint_loc(tav_room, "Common Room", "Room", {"room_role": "tavern"}, parent=tav_struct)

    _mint_soul("ptp_noble1", "Lady Aelfgifu", noble=True, roles=["Noble"], gender="Female", home=fort_id)
    _mint_soul("ptp_noble2", "Lord Leofric", noble=True, roles=["Noble"], gender="Male", home=fort_id)
    _mint_soul("ptp_serv", "Hilda Servant", noble=False, roles=["Servant"], gender="Female", home=fort_id)
    _mint_soul("ptp_male_npc", "Osric Clerk", noble=False, roles=["Resident"], gender="Male", home=fort_id)

    player, _ = main.fetch_characters(conn, scene_ids=[pid])
    sp_noble1 = {"id": "ptp_noble1", "name": "Lady Aelfgifu", "roles": ["Noble"], "is_noble": True, "gender": "Female", "age": 30}
    sp_noble2 = {"id": "ptp_noble2", "name": "Lord Leofric", "roles": ["Noble"], "is_noble": True, "gender": "Male", "age": 30}
    sp_serv = {"id": "ptp_serv", "name": "Hilda Servant", "roles": ["Servant"], "is_noble": False, "gender": "Female", "age": 30}
    sp_male = {"id": "ptp_male_npc", "name": "Osric Clerk", "roles": ["Resident"], "is_noble": False, "gender": "Male", "age": 30}
    cast = [player, sp_noble1, sp_noble2, sp_serv, sp_male]
    for a in cast:
        for b in cast:
            if a["id"] != b["id"]:
                name_knowledge.ensure_knows_name(conn, a["id"], b["id"], "met", now - 60)

    # =========================================================================
    # 1. eat & offer_drink
    # =========================================================================
    print("\n=== 1. eat & offer_drink ===")
    _set_barn(fort_id, grain=0.0, ale=0.0, wine=0.0)
    locs_ch = {c["id"]: ch_room for c in cast}
    m_dry = deed_menu.build_deed_menu(conn, sp_serv, cast, locations=locs_ch, room_id=ch_room, now_min=now)
    v_dry = _verbs(m_dry)
    check("1a dry chamber omits eat, drink, offer_drink",
          not m_dry["can_eat"] and not m_dry["can_drink"] and not ({"eat", "drink", "offer_drink"} & v_dry),
          f"can_eat={m_dry['can_eat']} can_drink={m_dry['can_drink']} v={v_dry & {'eat','drink','offer_drink'}}")
    r_drop_eat = dax.execute_structured(
        conn, sp_serv, {"grammar": "json_schema", "acts": [{"verb": "eat"}]},
        m_dry, locations=locs_ch, tag="ptp")
    check("1b verb fence drops stray eat in dry chamber", r_drop_eat == [], str(r_drop_eat))

    btl = kt.mint_bottle(conn, "wine_bottle", owner_cid=pid, room_id=ch_room, now_min=now)
    m_btl = deed_menu.build_deed_menu(conn, sp_serv, cast, locations=locs_ch, room_id=ch_room, now_min=now)
    v_btl = _verbs(m_btl)
    check("1c chamber with bottle offers drink & offer_drink (not eat)",
          m_btl["can_drink"] and not m_btl["can_eat"]
          and {"drink", "offer_drink"} <= v_btl and "eat" not in v_btl,
          str(v_btl & {"eat", "drink", "offer_drink"}))
    ri.destroy_item(conn, btl)

    locs_hall = {c["id"]: hall_room for c in cast}
    m_bare = deed_menu.build_deed_menu(conn, sp_serv, cast, locations=locs_hall, room_id=hall_room, now_min=now)
    check("1d dining hall with bare board omits eat",
          not m_bare["can_eat"] and "eat" not in _verbs(m_bare))

    _set_barn(fort_id, grain=40.0, ale=3.0, wine=2.0)
    m_board = deed_menu.build_deed_menu(conn, sp_serv, cast, locations=locs_hall, room_id=hall_room, now_min=now)
    v_board = _verbs(m_board)
    check("1e stocked dining hall exposes can_eat + eat variant",
          m_board["can_eat"] and "eat" in v_board and "drink" in v_board and "offer_drink" in v_board)
    r_ok_eat = dax.execute_structured(
        conn, sp_serv, {"grammar": "json_schema", "acts": [{"verb": "eat"}]},
        m_board, locations=locs_hall, tag="ptp")
    check("1f json_schema eat act passes verb fence and executes on stocked board",
          len(r_ok_eat) == 1 and r_ok_eat[0].get("verb") == "eat"
          and r_ok_eat[0].get("kind") == "consume" and r_ok_eat[0].get("ok") is True,
          str(r_ok_eat))

    locs_tav = {c["id"]: tav_room for c in cast}
    m_tav = deed_menu.build_deed_menu(conn, sp_serv, cast, locations=locs_tav, room_id=tav_room, now_min=now)
    check("1g venue room exposes can_eat + eat variant",
          m_tav["can_eat"] and "eat" in _verbs(m_tav))
    check("1h dialogue_prompts documents offer_drink with person ID in reach",
          "'offer_drink'" in dp.DLG_STATIC_SCHEMA and "person ID in reach" in dp.DLG_STATIC_SCHEMA)

    # =========================================================================
    # 2. command rank filter
    # =========================================================================
    print("\n=== 2. command rank filter ===")
    m_cmd_serv = deed_menu.build_deed_menu(conn, sp_serv, cast, locations=locs_ch, room_id=ch_room, now_min=now)
    check("2a commoner/servant has empty command_targets and no command variant",
          m_cmd_serv["command_targets"] == [] and "command" not in _verbs(m_cmd_serv),
          str(m_cmd_serv["command_targets"]))
    r_drop_cmd = dax.execute_structured(
        conn, sp_serv,
        {"grammar": "json_schema",
         "acts": [{"verb": "command", "target": deed_menu.alias_for(m_cmd_serv, "ptp_male_npc"),
                   "do": "release", "place": None, "who": None, "minutes": None}]},
        m_cmd_serv, locations=locs_ch, tag="ptp")
    check("2b verb fence drops stray command from commoner", r_drop_cmd == [], str(r_drop_cmd))

    m_cmd_peers = deed_menu.build_deed_menu(
        conn, sp_noble1, [player, sp_noble1, sp_noble2], locations=locs_ch, room_id=ch_room, now_min=now)
    check("2c noble facing only player and same-rank peer sees no command variant",
          m_cmd_peers["command_targets"] == [] and "command" not in _verbs(m_cmd_peers),
          str(m_cmd_peers["command_targets"]))

    m_cmd_noble = deed_menu.build_deed_menu(conn, sp_noble1, cast, locations=locs_ch, room_id=ch_room, now_min=now)
    cmd_v = _variant(m_cmd_noble, "command")
    cmd_enum = set(((cmd_v or {}).get("properties") or {}).get("target", {}).get("enum") or ())
    want_aliases = {deed_menu.alias_for(m_cmd_noble, "ptp_serv"), deed_menu.alias_for(m_cmd_noble, "ptp_male_npc")}
    check("2d noble sees command ONLY for lower-station non-player targets (never player or peer)",
          cmd_v is not None and cmd_enum == want_aliases
          and "c0" not in cmd_enum and deed_menu.alias_for(m_cmd_noble, "ptp_noble2") not in cmd_enum,
          f"got={cmd_enum} want={want_aliases}")
    check("2e dialogue_prompts notes parley member refusal and lord's standing order",
          "answer or refuse" in dp.DLG_STATIC_SCHEMA
          and "cannot override" in dp.DLG_STATIC_SCHEMA
          and "lord's standing order" in dp.DLG_STATIC_SCHEMA)

    # =========================================================================
    # 3. Council vote & leave_room grammar alignment
    # =========================================================================
    print("\n=== 3. Council vote & leave_room alignment ===")
    ps.set_formal(True, chair_id=pid, ev_id="ptp_ev", ends_abs=now + 60,
                  seated=[pid, "ptp_noble1", "ptp_noble2"], room_id=hall_room)
    try:
        ps.put_motion("That the bridge be mended")
        m_deb = deed_menu.build_deed_menu(
            conn, sp_noble1, cast, locations=locs_hall, room_id=hall_room,
            now_min=now, formal_council=True)
        sch_deb = deed_menu.turn_schema(m_deb, formal=True)
        check("3a during debate (voting_open False), division_live is False and vote is locked null",
              m_deb["division_live"] is False
              and sch_deb["properties"]["vote"] == {"type": "null"},
              str(sch_deb["properties"]["vote"]))
        check("3b during formal council sitting without order_put, leave_room is locked False",
              sch_deb["properties"]["leave_room"] == {"const": False},
              str(sch_deb["properties"]["leave_room"]))
        check("3c DLG_COUNCIL_RULE states seat-keeping ('leave_room': false)",
              "leave_room" in dp.DLG_COUNCIL_RULE and "false" in dp.DLG_COUNCIL_RULE)

        ps.set_phase(ps.PHASE_DIVIDING)
        m_div = deed_menu.build_deed_menu(
            conn, sp_noble1, cast, locations=locs_hall, room_id=hall_room,
            now_min=now, formal_council=True)
        sch_div = deed_menu.turn_schema(m_div, formal=True)
        _v_any = (sch_div["properties"]["vote"] or {}).get("anyOf") or []
        _v_obj = next((x for x in _v_any if x.get("type") == "object"), None)
        check("3d during live division (voting_open True), division_live is True and vote enum unlocks",
              m_div["division_live"] is True and _v_obj is not None
              and (_v_obj["properties"]["cast"].get("enum") == ["for", "against", "abstain"]),
              str(sch_div["properties"]["vote"]))

        # DYN_THREAD_SCHED_* & DYN_THREAD_DUTY_* suppression during formal council
        _sched_cases = [
            (ddp.DYN_THREAD_SCHED_HERE, {"act": "Keeping books", "room": "Solar"}),
            (ddp.DYN_THREAD_SCHED_ELSEWHERE, {"act": "Keeping books", "room": "Solar", "here": "in Council Hall, "}),
            (ddp.DYN_THREAD_DUTY_HERE, {"duty": "On watch"}),
            (ddp.DYN_THREAD_DUTY_AWAY, {"duty": "On watch"}),
        ]
        _all_sup = all("leave_room" not in ddp.thread_sched_line(t, formal_council=True, **kw)
                       for t, kw in _sched_cases)
        _auto_sup = all("leave_room" not in ddp.thread_sched_line(t, **kw)
                        for t, kw in _sched_cases)
        _kept_off = all("leave_room true" in ddp.thread_sched_line(t, formal_council=False, **kw)
                        for t, kw in _sched_cases)
        check("3e thread_sched_line suppresses leave_room true in formal council (explicit & auto) and keeps it outside",
              _all_sup and _auto_sup and _kept_off)
    finally:
        ps.set_formal(False)

    # =========================================================================
    # 4. blackmail & slander accuracy
    # =========================================================================
    print("\n=== 4. blackmail & slander accuracy ===")
    # Lady target (NPC-to-NPC female)
    d_f = deeds.record(conn, "intimacy", "ptp_noble1", partner_ids=["ptp_male_npc"],
                       facts=["married_other"], minute=now - 500)
    deeds.learn(conn, "ptp_serv", d_f, "told", now - 400, feel=False, queue=False)
    r_bm_f = blackmail.open_demand(conn, "ptp_serv", "ptp_noble1", d_f, "coin",
                                   via="in_person", now_min=now, amount=20)
    assert r_bm_f.get("ok"), f"failed opening female blackmail: {r_bm_f}"
    sess_bm_f = type("S", (), {"members": {"ptp_serv", "ptp_noble1"}})()
    m_holder_f = deed_menu.build_deed_menu(
        conn, sp_serv, [sp_serv, sp_noble1], sess_bm_f, locations=locs_ch, room_id=ch_room, now_min=now)
    note_hf = deed_menu.menu_prompt_lines(m_holder_f)["blackmail_put"]
    check("4a holder note parameterizes lady target name & 'She', warns of extorted crime, no hardcoded 'the lord'",
          "Lady Aelfgifu" in note_hf and "She gave no answer yet." in note_hf
          and "to the lord" not in note_hf and "He has not" not in note_hf
          and "extorted" in note_hf,
          note_hf)
    blackmail.settle_response(conn, r_bm_f["demand"]["id"], "refuse", now + 1)

    # Male NPC target (NPC-to-NPC male)
    d_m = deeds.record(conn, "intimacy", "ptp_male_npc", partner_ids=["ptp_noble1"],
                       facts=["married_other"], minute=now - 480)
    deeds.learn(conn, "ptp_serv", d_m, "told", now - 390, feel=False, queue=False)
    r_bm_m = blackmail.open_demand(conn, "ptp_serv", "ptp_male_npc", d_m, "coin",
                                   via="in_person", now_min=now + 2, amount=15)
    assert r_bm_m.get("ok"), f"failed opening male blackmail: {r_bm_m}"
    sess_bm_m = type("S", (), {"members": {"ptp_serv", "ptp_male_npc"}})()
    m_holder_m = deed_menu.build_deed_menu(
        conn, sp_serv, [sp_serv, sp_male], sess_bm_m, locations=locs_ch, room_id=ch_room, now_min=now + 2)
    note_hm = deed_menu.menu_prompt_lines(m_holder_m)["blackmail_put"]
    check("4b holder note parameterizes male NPC target name & 'He' cleanly",
          "Osric Clerk" in note_hm and "He gave no answer yet." in note_hm
          and "to the lord" not in note_hm and "extorted" in note_hm,
          note_hm)
    blackmail.settle_response(conn, r_bm_m["demand"]["id"], "refuse", now + 3)

    # Bare / unknown-gender fallback
    note_h_bare = deed_menu.menu_prompt_lines({"blackmail_pressing": {"id": "bm_bare"}})["blackmail_put"]
    check("4c bare blackmail_pressing renders cleanly with They fallback and no raw {slots}",
          "They gave no answer yet." in note_h_bare and "{" not in note_h_bare, note_h_bare)

    # Target notes (true and false tale)
    note_tgt = deed_menu.blackmail_target_note({
        "id": "bm_t", "from_name": "Hilda", "deed_line": "that you stole",
        "demand_line": "20 pence", "extort_n": 1, "can_comply": True, "false_tale": False})
    note_tgt_f = deed_menu.blackmail_target_note({
        "id": "bm_tf", "from_name": "Hilda", "deed_line": "that you stole",
        "demand_line": "20 pence", "extort_n": 1, "can_comply": True, "false_tale": True})
    check("4d blackmail target notes state temporary silence vs refusal pressing/exposure",
          "silence for now" in note_tgt and "permanent erasure" in note_tgt
          and "refusing" in note_tgt and "exposing" in note_tgt
          and "silence for now" in note_tgt_f and "permanent erasure" in note_tgt_f,
          f"t={note_tgt!r}")

    # Rumours slander wording
    tale_s = rumours.TALE_CHOICE_TEXT.format(
        target_name="Osric", deed_words="took coin", motive="your grudge")
    bring_s = rumours.BRING_CHOICE_TEXT.format(
        matter="theft", target_name="Osric", motive="your grudge")
    check("4e TALE_CHOICE_TEXT and BRING_CHOICE_TEXT state formal slander crime on exposure",
          "slander" in tale_s.lower() and "slander" in bring_s.lower()
          and "{" not in tale_s and "{" not in bring_s,
          f"tale={tale_s!r} bring={bring_s!r}")

    # =========================================================================
    # 5. Parley action nuance
    # =========================================================================
    print("\n=== 5. Parley action nuance ===")
    s_head = dp.DLG_STATIC_SCHEMA_HEAD
    r_head = dp.DLG_STATIC_RULES_HEAD
    check("5a touch clarifies unilateral landing & caress jealousy sight",
          "unilaterally" in s_head and "without waiting for consent" in s_head
          and "jealousy" in s_head)
    check("5b offer clarifies intercourse opposite-sex + intimate hold, drops lie_together, notes feeding offers",
          "opposite-sex" in s_head and "intimate hold" in s_head
          and "lie_together" not in s_head
          and "ask_drink" in s_head and "offer_neck" in s_head and "one turn" in s_head)
    check("5c whisper clarifies heard by all members of current talk, hidden from bystanders",
          "all members of the current talk" in r_head and "bystanders" in r_head
          and "all talk members hear" in s_head)
    check("5d break_up clarifies current bond, not permanent bar",
          "Permanently ends" not in s_head and "not a permanent bar" in s_head)
    check("5e undress notes witness/scandal stakes in company",
          "scandal" in s_head and "witnesses" in s_head)

    # =========================================================================
    # 6. LLM Prompt Law & registry hygiene + volatile reminder cap
    # =========================================================================
    print("\n=== 6. LLM Prompt Law, registry hygiene & reminder cap ===")
    _today = _rows("MATCH (g:GameState) RETURN g.current_date")[0][0]
    conn.execute(
        "MATCH (c:Character {id: $c}) SET c.pregnant_since = $s, c.pregnant_due = $d, c.pregnant_by = $b",
        {"c": "ptp_serv", "s": _today - datetime.timedelta(days=12),
         "d": _today + datetime.timedelta(days=260), "b": "ptp_male_npc"},
    )
    _unaware_rendered = le.pregnancy_prompt_line(conn, "ptp_serv")
    _pink_elephant = ("with child", "pregnant", "pregnancy", "courses", "suspect", "baby", "babe")
    check("6a DYN_PREG_UNAWARE has zero pink-elephant pregnancy words & renders mild bodily cues",
          bool(_unaware_rendered.strip())
          and not any(w in _unaware_rendered.lower() for w in _pink_elephant)
          and "{" not in _unaware_rendered,
          _unaware_rendered)

    _bad_suspect = ("missed your courses, twice now", "dare not hope", "you are tired, nothing more")
    check("6b DYN_PREG_SUSPECT_CONFIDE/GUARD replace quoted/parrot sample lines",
          not any(w in (ddx.DYN_PREG_SUSPECT_CONFIDE + " " + ddx.DYN_PREG_SUSPECT_GUARD).lower()
                  for w in _bad_suspect))

    _bad_reck = ("I am forty-two", "smith at Ely", "wept over the old hurt", "wrong altar")
    check("6c reckoning._SYSTEM has zero quoted sample lines or vignettes",
          not any(w in reckoning._SYSTEM for w in _bad_reck))

    _bad_cliches = ('"okay"', '"process feelings"', '"boundaries"', '"toxic"', '"trauma"',
                    '"anxiety"', '"not X, but Y"', '"not merely X"', '"isn\'t just"',
                    '"wolf"', '"lambs"', '"vultures"', '"a mix of"', '"symphony of"', '"part of me"')
    check("6d dialogue_prompts.DLG_STATIC_RULES_HEAD has zero quoted modern AI cliché lists",
          not any(w in dp.DLG_STATIC_RULES_HEAD for w in _bad_cliches),
          str([w for w in _bad_cliches if w in dp.DLG_STATIC_RULES_HEAD]))

    # Exact slot & edge-whitespace hygiene on BOTH dynamic registries
    _slot_re = re.compile(r"\{([A-Za-z_][A-Za-z0-9_]*)\}")
    _reg_errs = []
    for mod, reg in ((ddp, ddp.REGISTRY), (ddx, ddx.EXT_REGISTRY)):
        for e in reg:
            txt = getattr(mod, e["const"])
            found = tuple(sorted(set(_slot_re.findall(txt))))
            decl = tuple(sorted(e["slots"]))
            if found != decl:
                _reg_errs.append(f"{e['const']}: found={found} decl={decl}")
            if txt != txt.strip():
                _reg_errs.append(f"{e['const']}: edge whitespace")
    check("6e ddp.REGISTRY and ddx.EXT_REGISTRY have exact slot parity & no edge whitespace",
          not _reg_errs, "; ".join(_reg_errs[:5]))

    # Volatile menu reminder priority cap on a worst-case bloated menu
    _bloated = {
        "people": [{"id": "p1", "label": "Aldric"}, {"id": "p2", "label": "Bram"}],
        "alias": {"c1": "p1", "c2": "p2", "x1": "bm_99", "s1": "d_seal", "b1": "inf_1"},
        "alias_of": {"p1": "c1", "p2": "c2", "bm_99": "x1", "d_seal": "s1", "inf_1": "b1"},
        "speaker_id": "spk",
        "speaker_minor": True,
        "blackmail_put": {"id": "bm_99"},
        "put_to": {"id": "d_acc", "line": "took coin", "true": True},
        "answer_plot": {"asker": "Aldric"},
        "seal_break_deeds": [{"id": "d_seal"}],
        "infants": [{"id": "inf_1", "name": "Little Eda", "carrier_id": None, "in_cradle": True}],
        # 7+ ambient optional reminders stacking simultaneously:
        "council_lean_matter": "m_bridge",
        "gathering": {
            "kind": "tournament", "title": "May Lists", "phase": "joust_rounds",
            "favour_targets": ["p1"],
            "plot_clue": {"detail": "a sawn lance", "target_name": "Aldric"},
        },
        "tellable_deeds": [{"id": "d_tell", "line": "something"}],
        "speaker_vampire": True,
        "bite_targets": ["p1"],
        "feed_offers": {"ask_drink": ["p1"], "offer_neck": ["p2"]},
        "speaker_witch": True,
        "witch_craft_targets": ["p1"],
        "witch_initiate_targets": ["p1"],
        "witch_coven_targets": ["p2"],
        "amends_targets": ["p1"],
        "arm_wrestle_targets": ["p1"],
        "purse": 100,
    }
    _bl_people = deed_menu.menu_prompt_lines(_bloated)["people"]
    check("6f bloated menu keeps EVERY critical act target & safety cue",
          "[c1]" in _bl_people and "[c2]" in _bl_people
          and "x1" in _bl_people and "[s1]" in _bl_people and "[b1]" in _bl_people
          and deed_menu.CHAPERONE_ACT_LINE in _bl_people
          and deed_menu.PUT_TO_ACT_LINE in _bl_people
          and "a sawn lance" in _bl_people,
          _bl_people)
    _kept_amb = [
        deed_menu.COUNCIL_LEAN_CUE in _bl_people,
        "May Lists" in _bl_people,
        deed_menu.TELL_ACT_LINE in _bl_people,
    ]
    _dropped_amb = [
        deed_menu.VAMPIRE_BITE_ACT_LINE in _bl_people,
        "witch_craft_offer" in _bl_people,
        deed_menu.AMENDS_OFFER_LINE in _bl_people,
        "CHALLENGE SOMEONE TO ARM-WRESTLE" in _bl_people,
    ]
    check("6g bloated menu caps ambient reminders at VOLATILE_REMINDER_CAP by priority",
          deed_menu.VOLATILE_REMINDER_CAP == 3
          and all(_kept_amb) and not any(_dropped_amb),
          f"kept={_kept_amb} dropped={_dropped_amb}")

    print(f"\n{PASS} passed, {len(FAILS)} failed")
    if FAILS:
        print("FAILED:", FAILS)
        sys.exit(1)


if __name__ == "__main__":
    main_probe()
