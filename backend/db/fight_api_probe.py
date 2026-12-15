"""
fight_api_probe.py — HTTP-free probe for Phase B6-api (fight, body, physician
and keep-to-bed route functions).

Runs on a COPY of the world (never the live file):
    backend\\.venv\\Scripts\\python.exe backend\\db\\run_probes.py --probe fight_api_probe
"""
from __future__ import annotations

import os
import shutil
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
BACKEND_DIR = os.path.abspath(os.path.join(HERE, ".."))
if BACKEND_DIR not in sys.path:
    sys.path.insert(0, BACKEND_DIR)


def _find_main_checkout() -> str:
    cur = os.path.abspath(HERE)
    while True:
        marker = os.path.join(cur, ".git")
        if os.path.isfile(marker):
            with open(marker, "r", encoding="utf-8", errors="replace") as fh:
                line = fh.readline().strip()
            if line.startswith("gitdir:"):
                gitdir = line.split(":", 1)[1].strip()
                norm = gitdir.replace("\\", "/")
                if "/.git/worktrees/" in norm:
                    return os.path.normpath(norm.split("/.git/worktrees/")[0])
        elif os.path.isdir(marker) and os.path.isdir(os.path.join(cur, "worlds")):
            return cur
        parent = os.path.dirname(cur)
        if parent == cur:
            break
        cur = parent
    return os.path.abspath(os.path.join(HERE, "..", ".."))


def _ensure_world_copy() -> str | None:
    """When run outside run_probes.py, copy the world into a scratch dir and set
    SOVEREIGN_WORLD_DIR so `import main` never opens the live world."""
    if os.environ.get("SOVEREIGN_WORLD_DIR"):
        return None
    env_copy = os.environ.get("SOVEREIGN_PROBE_WORLD_COPY")
    if env_copy and os.path.exists(env_copy):
        os.environ["SOVEREIGN_WORLD_DIR"] = os.path.dirname(env_copy)
        return None

    root = _find_main_checkout()
    worlds_dir = os.path.join(root, "worlds")
    src_world_dir = None
    active_txt = os.path.join(worlds_dir, "active_world.txt")
    if os.path.isfile(active_txt):
        with open(active_txt, "r", encoding="utf-8") as fh:
            wid = fh.read().strip()
        cand = os.path.join(worlds_dir, wid)
        if os.path.exists(os.path.join(cand, "world.kuzu")):
            src_world_dir = cand
    if not src_world_dir and os.path.isdir(worlds_dir):
        for name in sorted(os.listdir(worlds_dir)):
            cand = os.path.join(worlds_dir, name)
            if os.path.exists(os.path.join(cand, "world.kuzu")):
                src_world_dir = cand
                break
    if not src_world_dir:
        raise RuntimeError(f"No world.kuzu found under {worlds_dir}")

    base_tmp = os.environ.get("SOVEREIGN_PROBE_WORK_DIR") or tempfile.gettempdir()
    os.makedirs(base_tmp, exist_ok=True)
    tmp_dir = tempfile.mkdtemp(prefix="fight_api_probe_", dir=base_tmp)
    for fn in ("world.kuzu", "world.kuzu.wal", "world.json", "layout.json"):
        s = os.path.join(src_world_dir, fn)
        if os.path.isfile(s):
            shutil.copy2(s, os.path.join(tmp_dir, fn))
        elif os.path.isdir(s):
            shutil.copytree(s, os.path.join(tmp_dir, fn))
    os.environ["SOVEREIGN_WORLD_DIR"] = tmp_dir
    return tmp_dir


_CREATED_TMP = _ensure_world_copy()
os.environ.setdefault("SOVEREIGN_NO_LLM", "1")

import main  # noqa: E402  — boots the world copy
import fight_api  # noqa: E402
import player_api  # noqa: E402
from db import arms  # noqa: E402
from db import conditions  # noqa: E402
from db import drama_engine as de  # noqa: E402
from db import fight  # noqa: E402
from db import outfit_store  # noqa: E402

PASSED: list[str] = []
FAILED: list[str] = []


def check(name: str, cond: bool, detail: str = "") -> None:
    (PASSED if cond else FAILED).append(name)
    print(
        ("PASS " if cond else "FAIL ")
        + name
        + (f" — {detail}" if detail and not cond else ""),
        flush=True,
    )


def rows(conn, q: str, p: dict | None = None) -> list:
    res = conn.execute(q, p or {})
    out = []
    while res.has_next():
        out.append(res.get_next())
    return out


def _place_char(conn, cid: str, room_id: str) -> None:
    conn.execute(
        "MATCH (c:Character {id: $cid})-[r:LOCATED_IN]->(:LocationNode) DELETE r",
        {"cid": cid},
    )
    conn.execute(
        "MATCH (c:Character {id: $cid}), (l:LocationNode {id: $rid}) "
        "CREATE (c)-[:LOCATED_IN]->(l)",
        {"cid": cid, "rid": room_id},
    )
    if isinstance(getattr(main, "character_locations", None), dict):
        main.character_locations[cid] = room_id


def _strip_weapons(conn, cid: str) -> None:
    """Remove any worn blade or owned weapon from `cid` on the world copy."""
    rec = outfit_store.load_outfit(conn, cid) or {}
    worn = dict(rec.get("worn") or {})
    if "blade" in worn:
        worn.pop("blade", None)
        outfit_store.wear(conn, cid, worn)
    conn.execute(
        "MATCH (c:Character {id: $cid})-[r:OWNS_ITEM]->(:ItemNode) DELETE r",
        {"cid": cid},
    )


def run_probe() -> int:
    conn = main.conn
    fight_api.configure(conn)

    # Locate the player, his bed room, and an adjacent room in the same structure.
    p_rows = rows(
        conn,
        "MATCH (c:Character) WHERE 'Player' IN c.roles RETURN c.id ORDER BY c.id LIMIT 1",
    )
    if not p_rows:
        check("setup_player", False, "no Player character found")
        return 1
    pid = p_rows[0][0]

    bed_rows = rows(
        conn,
        "MATCH (c:Character {id: $pid})-[:SLEEPS_AT]->(r:LocationNode) "
        "RETURN r.id ORDER BY r.id LIMIT 1",
        {"pid": pid},
    )
    cur_rows = rows(
        conn,
        "MATCH (c:Character {id: $pid})-[:LOCATED_IN]->(r:LocationNode) "
        "RETURN r.id ORDER BY r.id LIMIT 1",
        {"pid": pid},
    )
    bed_room = bed_rows[0][0] if bed_rows else (cur_rows[0][0] if cur_rows else "")
    # The pristine testbed seats the lord in the keep itself (a Fortification),
    # not in a Room, and generates no rooms inside the keep: pick any two
    # door-connected Rooms (a keep's if it has them), so "adjacent room" and
    # the walk in step 7 are real.
    _bed_type = rows(conn, "MATCH (l:LocationNode {id: $id}) RETURN l.type",
                     {"id": bed_room}) if bed_room else []
    if bed_room and not (_bed_type and _bed_type[0][0] == "Room"):
        _pair = rows(
            conn,
            "MATCH (f:LocationNode {id: $f})-[:CONTAINS*1..5]->(a:LocationNode)"
            "-[:CONNECTS_TO]-(b:LocationNode) "
            "WHERE a.type = 'Room' AND b.type = 'Room' "
            "RETURN a.id, b.id ORDER BY a.id, b.id LIMIT 1",
            {"f": bed_room},
        )
        if not _pair:
            _pair = rows(
                conn,
                "MATCH (a:LocationNode)-[:CONNECTS_TO]-(b:LocationNode) "
                "WHERE a.type = 'Room' AND b.type = 'Room' "
                "RETURN a.id, b.id ORDER BY a.id, b.id LIMIT 1",
            )
        if _pair:
            bed_room = _pair[0][0]
            bed_rows = []
    if not bed_rows and bed_room:
        conn.execute(
            "MATCH (c:Character {id: $pid}), (r:LocationNode {id: $rid}) "
            "CREATE (c)-[:SLEEPS_AT]->(r)",
            {"pid": pid, "rid": bed_room},
        )

    # Find another room adjacent or in the same structure/fort as bed_room.
    adj_list = []
    try:
        from db import sneak_state
        adj_list = list(sneak_state._adjacent_rooms(conn, bed_room) or [])
    except Exception:
        adj_list = []
    if adj_list:
        other_room = sorted(adj_list)[0]
    else:
        adj_rows = rows(
            conn,
            "MATCH (s:LocationNode)-[:CONTAINS]->(r1:LocationNode {id: $rid}), "
            "(s)-[:CONTAINS]->(r2:LocationNode) "
            "WHERE r2.id <> $rid AND r2.type = 'Room' "
            "RETURN r2.id ORDER BY r2.id LIMIT 1",
            {"rid": bed_room},
        )
        if not adj_rows:
            adj_rows = rows(
                conn,
                "MATCH (r:LocationNode) WHERE r.type = 'Room' AND r.id <> $rid "
                "RETURN r.id ORDER BY r.id LIMIT 1",
                {"rid": bed_room},
            )
        other_room = adj_rows[0][0]

    # Set daytime clock so everyone is awake.
    conn.execute("MATCH (g:GameState) SET g.current_time = 720, g.fight_state = '', g.succession = ''")

    from db.household_generator import role_key_of

    # Pick an existing living non-player character to act as our test opponent in bed_room
    # (never CREATE a partial Character node — Kuzu law #10 / null_insert_probe).
    cand_rows = rows(
        conn,
        "MATCH (c:Character) "
        "WHERE coalesce(c.is_dead, false) = false "
        "RETURN c.id, c.roles ORDER BY c.id",
    )
    target_cid = ""
    # fight.start refuses a child under twelve: pick a grown opponent.
    _today = rows(conn, "MATCH (g:GameState) RETURN g.current_date")[0][0]
    _cut = _today.replace(year=_today.year - 18, day=min(_today.day, 28))
    _grown = {
        r[0] for r in rows(
            conn,
            "MATCH (c:Character) WHERE c.dob IS NOT NULL AND c.dob < $d RETURN c.id",
            {"d": _cut},
        )
    }
    for cid_cand, roles_cand in cand_rows:
        rlist = list(roles_cand or [])
        if "Player" in rlist or role_key_of(rlist) == "physician":
            continue
        if not outfit_store.is_martial(rlist) and cid_cand in _grown:
            target_cid = cid_cand
            break
    if not target_cid and cand_rows:
        for cid_cand, roles_cand in cand_rows:
            if "Player" not in list(roles_cand or []):
                target_cid = cid_cand
                break

    conn.execute(
        "MATCH (c:Character {id: $id}) "
        "SET c.is_dead = false, c.gaoled_until_day = 0, c.health = 100, "
        "c.roles = ['Commoner'], c.temp_traits = '[]'",
        {"id": target_cid},
    )
    _strip_weapons(conn, target_cid)
    _place_char(conn, pid, bed_room)
    _place_char(conn, target_cid, bed_room)
    conn.execute("MATCH (c:Character {id: $pid}) SET c.health = 100, c.temp_traits = '[]'", {"pid": pid})

    # Move any existing physicians and guards out of bed_room so tests are isolated.
    other_npcs = rows(
        conn,
        "MATCH (c:Character)-[:LOCATED_IN]->(r:LocationNode {id: $rid}) "
        "RETURN c.id ORDER BY c.id",
        {"rid": bed_room},
    )
    for (o_cid,) in other_npcs:
        if o_cid not in (pid, target_cid):
            _place_char(conn, o_cid, other_room)
    if isinstance(getattr(main, "character_locations", None), dict):
        for o_cid, loc_id in list(main.character_locations.items()):
            if loc_id == bed_room and o_cid not in (pid, target_cid):
                main.character_locations[o_cid] = other_room
    for p_cid, p_roles in cand_rows:
        if p_cid not in (pid, target_cid) and role_key_of(p_roles) == "physician":
            _place_char(conn, p_cid, other_room)

    # 1. Start a fists fight with an NPC in the player's room -> state present.
    r_start = fight_api.post_fight_start(
        fight_api.FightStartRequest(target_cid=target_cid, mode="fists")
    )
    st = fight_api.get_fight_state()
    hud = player_api.player_hud()
    check(
        "start_fists_and_state",
        bool(r_start.get("ok"))
        and isinstance(st, dict)
        and st.get("kind") == "brawl"
        and pid in (st.get("a") or [])
        and target_cid in (st.get("b") or [])
        and isinstance(hud.get("fight"), dict),
        f"r_start={r_start} st={st}",
    )

    # 2. Move strike -> exchange advances.
    r_move = fight_api.post_fight_move(fight_api.FightMoveRequest(move="strike"))
    check(
        "move_strike_advances",
        bool(r_move.get("ok"))
        and int(r_move.get("exchange", 0)) == 1
        and "player_died" in r_move,
        f"r_move={r_move}",
    )

    # 3. Yield / spare ends it, state null after.
    cur = fight.current(conn)
    if cur is None:
        # Restart if the first strike happened to end the fight.
        fight_api.post_fight_start(
            fight_api.FightStartRequest(target_cid=target_cid, mode="fists")
        )
        cur = fight.current(conn)
    # Test spare when the opponent yields:
    if isinstance(cur, dict):
        cur["awaiting_yield"] = True
        if target_cid in (cur.get("fighters") or {}):
            cur["fighters"][target_cid]["yielded"] = True
        fight._save_fight_state(conn, cur)
    r_spare = fight_api.post_fight_move(fight_api.FightMoveRequest(move="spare"))
    st_after_spare = fight_api.get_fight_state()

    # Also test player yield directly ending an active fight:
    conn.execute("MATCH (c:Character {id: $id}) SET c.health = 100, c.temp_traits = '[]'", {"id": target_cid})
    fight_api.post_fight_start(
        fight_api.FightStartRequest(target_cid=target_cid, mode="fists")
    )
    r_yield = fight_api.post_fight_move(fight_api.FightMoveRequest(move="yield"))
    st_after_yield = fight_api.get_fight_state()
    check(
        "yield_or_spare_ends_fight",
        bool(r_spare.get("ok"))
        and bool(r_spare.get("ended"))
        and st_after_spare is None
        and bool(r_yield.get("ok"))
        and bool(r_yield.get("ended"))
        and st_after_yield is None,
        f"r_spare={r_spare} st_after_spare={st_after_spare} r_yield={r_yield} st_after_yield={st_after_yield}",
    )

    # 4. Steel refused with no weapon.
    _strip_weapons(conn, pid)
    w_now = arms.weapon_of(conn, pid)
    r_steel = fight_api.post_fight_start(
        fight_api.FightStartRequest(target_cid=target_cid, mode="steel")
    )
    check(
        "steel_refused_unarmed",
        w_now == "fists"
        and not r_steel.get("ok")
        and bool(r_steel.get("reason"))
        and fight_api.get_fight_state() is None,
        f"w_now={w_now} r_steel={r_steel}",
    )

    # ------------------------------------------------------------------
    # B8. The Taunt over the API, and the talk after the fight.
    # ------------------------------------------------------------------
    from db import fight_voice

    def _close_any_talk():
        try:
            main._clear_parley_state()
        except Exception:
            pass
        conn.execute("MATCH (g:GameState) SET g.current_mode = 'solo'")

    def _brawl_to_spare():
        """A plain fists brawl that ends with the foe yielding and the lord sparing him."""
        conn.execute(
            "MATCH (c:Character {id: $id}) SET c.health = 100, c.temp_traits = '[]'",
            {"id": target_cid},
        )
        _place_char(conn, pid, bed_room)
        _place_char(conn, target_cid, bed_room)
        s = fight_api.post_fight_start(
            fight_api.FightStartRequest(target_cid=target_cid, mode="fists"))
        cur_b = fight.current(conn)
        if isinstance(cur_b, dict):
            cur_b["awaiting_yield"] = True
            cur_b["fighters"][target_cid]["yielded"] = True
            fight._save_fight_state(conn, cur_b)
        m = fight_api.post_fight_move(fight_api.FightMoveRequest(move="spare"))
        return s, m

    _close_any_talk()
    fight_api.clear_last_fight()
    conn.execute("MATCH (g:GameState) SET g.fight_state = ''")

    # B8a: a taunt over /api/fight/move returns the line with no `say` (no model).
    s_t = fight_api.post_fight_start(
        fight_api.FightStartRequest(target_cid=target_cid, mode="fists"))
    st_t = fight_api.get_fight_state() or {}
    r_t = fight_api.post_fight_move(fight_api.FightMoveRequest(move="taunt"))
    t_lines = [ln for ln in (r_t.get("lines") or []) if ln.get("move") == "taunt"]
    check(
        "b8_taunt_offered_and_returns_line_without_say",
        bool(s_t.get("ok"))
        and "taunt" in (st_t.get("available_moves") or [])
        and st_t.get("taunt_at") == target_cid
        and bool(r_t.get("ok"))
        and len(t_lines) == 1
        and "say" not in t_lines[0]
        and t_lines[0].get("target") == target_cid,
        f"s_t={s_t.get('ok')} avail={st_t.get('available_moves')} r_t={r_t}",
    )
    if fight.current(conn):
        fight_api.post_fight_move(fight_api.FightMoveRequest(move="yield"))
    _close_any_talk()
    fight_api.clear_last_fight()
    conn.execute("MATCH (g:GameState) SET g.fight_state = ''")

    # B8b: the model's facts block: plain facts, no placeholder words, wound words
    # with no "You are" and no trailing stop.
    conditions.add(conn, target_cid, "wound", 2, de.now_abs(conn), source="fight",
                   detail="bruised ribs", fists=True)
    ww = fight_voice.wound_words(conn, target_cid)
    unhurt_ww = fight_voice.wound_words(conn, "no_such_soul")
    view = {"fighters": {target_cid: {"cid": target_cid, "age": 30, "weapon": "fists"},
                         pid: {"cid": pid, "weapon": "fists"}},
            "exchange": 2}
    facts = fight_voice.build_taunt_user(conn, view, target_cid, pid, True)
    check(
        "b8_wound_words_and_taunt_facts",
        bool(ww) and not ww.startswith("You are") and not ww.endswith(".")
        and unhurt_ww == ""
        and "Who you are:" in facts and "Your foe:" in facts
        and "the second exchange" in facts and "with fists" in facts
        and f"Your hurt: {ww}." in facts
        and facts.rstrip().endswith("Your foe just taunted you, and your temper has snapped.")
        and "None" not in facts,
        f"ww={ww!r} facts={facts!r}",
    )
    conn.execute("MATCH (c:Character {id: $id}) SET c.temp_traits = '[]'", {"id": target_cid})
    check(
        "b8_taunt_reply_is_none_without_a_model",
        fight_voice.taunt_reply(object(), conn, view, target_cid, pid, True) is None,
    )

    # B8c: /api/fight/after_talk refusals.
    now_c = fight_api._now_min()
    r_none = fight_api.post_fight_after_talk()
    check("b8_after_talk_refuses_with_no_record",
          not r_none.get("ok"), str(r_none))

    s_b, m_b = _brawl_to_spare()
    rec = fight_api._LAST_FIGHT.get(pid) or {}
    check(
        "b8_brawl_end_writes_the_record",
        bool(s_b.get("ok")) and bool(m_b.get("ended")) and rec.get("foe") == target_cid
        and rec.get("began") == "player" and rec.get("mode") == "fists"
        and rec.get("winner") == "player" and rec.get("foe_yielded") is True
        and rec.get("foe_spared") is True and rec.get("room") == bed_room
        and rec.get("talk_opened") is False and rec.get("talk_closed") is False,
        f"rec={rec} m_b={m_b}",
    )

    def _refused_with(key, value, label):
        old = rec.get(key)
        rec[key] = value
        r = fight_api.post_fight_after_talk()
        rec[key] = old
        check(label, not r.get("ok"), str(r))

    _refused_with("kind", "trial", "b8_after_talk_refuses_a_trial")
    _refused_with("foe_fled", True, "b8_after_talk_refuses_a_fled_foe")
    _refused_with("foe_out", True, "b8_after_talk_refuses_an_out_foe")
    _refused_with("foe_held_by_guard", True, "b8_after_talk_refuses_a_foe_held_by_a_guard")
    _refused_with("player_fled", True, "b8_after_talk_refuses_when_the_lord_fled")
    _refused_with("at", now_c - 31, "b8_after_talk_refuses_a_stale_record")
    _place_char(conn, target_cid, other_room)
    r_room = fight_api.post_fight_after_talk()
    _place_char(conn, target_cid, bed_room)
    check("b8_after_talk_refuses_a_different_room", not r_room.get("ok"), str(r_room))

    # A placeholder foe is dealt with first; a foe that stays unminted refuses.
    calls = []
    real_gen = main.generate_placeholder_character_on_demand

    def _stub_mint(c, cid):
        calls.append(cid)

    main.generate_placeholder_character_on_demand = _stub_mint
    conn.execute("MATCH (c:Character {id: $id}) SET c.is_placeholder = true", {"id": target_cid})
    r_unminted = fight_api.post_fight_after_talk()
    mode_unminted = rows(conn, "MATCH (g:GameState) RETURN g.current_mode")[0][0]
    check(
        "b8_after_talk_refuses_a_foe_who_stays_unminted",
        not r_unminted.get("ok") and calls == [target_cid] and mode_unminted != "parley",
        f"{r_unminted} calls={calls} mode={mode_unminted}",
    )

    def _stub_mint_ok(c, cid):
        calls.append(cid)
        c.execute("MATCH (x:Character {id: $id}) SET x.is_placeholder = false", {"id": cid})

    main.generate_placeholder_character_on_demand = _stub_mint_ok
    calls.clear()
    r_ok = fight_api.post_fight_after_talk()
    main.generate_placeholder_character_on_demand = real_gen
    mode_ok = rows(conn, "MATCH (g:GameState) RETURN g.current_mode")[0][0]
    members = set(main.active_parley_members)
    reason = str(main.parley_entry_reason.get(target_cid) or "")
    check(
        "b8_after_talk_opens_for_a_plain_brawl",
        bool(r_ok.get("ok")) and (r_ok.get("npc") or {}).get("id") == target_cid
        and bool((r_ok.get("npc") or {}).get("name"))
        and calls == [target_cid]
        and mode_ok == "parley" and members == {pid, target_cid}
        and "blows" in reason and rec.get("talk_opened") is True
        and any(t == "*The blows are over.*" for _w, t in list(main.session_history)[-2:]),
        f"{r_ok} calls={calls} mode={mode_ok} members={members} reason={reason!r}",
    )
    r_again = fight_api.post_fight_after_talk()
    now_d = fight_api._now_min()
    live_rec = fight_api.talk_after_fight_record(target_cid, now_d)
    other_rec = fight_api.talk_after_fight_record("someone_else", now_d)
    _close_any_talk()
    check(
        "b8_after_talk_second_call_refused_and_prompt_gate_follows_the_talk",
        not r_again.get("ok") and live_rec is rec and other_rec is None
        and rec.get("talk_closed") is True
        and fight_api.talk_after_fight_record(target_cid, now_d) is None,
        f"again={r_again} closed={rec.get('talk_closed')}",
    )

    # An abandoned fight never opens a talk: a new fight drops the record, and so does abandon.
    _brawl_to_spare()
    check("b8_record_present_before_a_new_fight", bool(fight_api._LAST_FIGHT.get(pid)))
    conn.execute("MATCH (c:Character {id: $id}) SET c.temp_traits = '[]'", {"id": target_cid})
    fight_api.post_fight_start(
        fight_api.FightStartRequest(target_cid=target_cid, mode="fists"))
    dropped_by_start = not fight_api._LAST_FIGHT
    fight.abandon(conn, fight_api._now_min(), locations=main.character_locations)
    r_ab = fight_api.post_fight_after_talk()
    check(
        "b8_after_talk_refuses_an_abandoned_fight",
        dropped_by_start and not fight_api._LAST_FIGHT and not r_ab.get("ok"),
        f"dropped_by_start={dropped_by_start} r_ab={r_ab}",
    )
    _close_any_talk()
    fight_api.clear_last_fight()
    conn.execute("MATCH (g:GameState) SET g.fight_state = ''")
    conn.execute(
        "MATCH (c:Character {id: $id}) SET c.health = 100, c.temp_traits = '[]', "
        "c.is_placeholder = false", {"id": target_cid})
    _place_char(conn, pid, bed_room)
    _place_char(conn, target_cid, bed_room)

    # 5. Tend with no physician in the room refused.
    conditions.add(
        conn,
        pid,
        "wound",
        2,
        de.now_abs(conn),
        source="fight",
        detail="bruised ribs",
        fists=True,
    )
    r_tend = fight_api.post_physician_tend(fight_api.PhysicianRequest(patient_cid=pid))
    dossier_self = player_api._character_dossier_impl(pid)
    check(
        "tend_refused_without_physician",
        not r_tend.get("ok")
        and "physician" in str(r_tend.get("reason") or "").lower()
        and bool(dossier_self.get("condition_line")),
        f"r_tend={r_tend} cond_line={dossier_self.get('condition_line')!r}",
    )

    # 6. keep_bed outside his bed's room refused (and allowed inside bed_room).
    _place_char(conn, pid, other_room)
    r_bed_out = fight_api.post_rest_keep_bed(fight_api.KeepBedRequest(hours=2))
    _place_char(conn, pid, bed_room)
    r_bed_in = fight_api.post_rest_keep_bed(fight_api.KeepBedRequest(hours=2))
    conds_after_bed = conditions.conditions_of(conn, pid)
    bed_min = int(((conds_after_bed[0].get("cond") or {}).get("bed_min") or 0)) if conds_after_bed else 0
    check(
        "keep_bed_outside_bedroom_refused",
        not r_bed_out.get("ok")
        and "bed" in str(r_bed_out.get("reason") or "").lower()
        and bool(r_bed_in.get("ok"))
        and bed_min >= 120,
        f"r_bed_out={r_bed_out} r_bed_in={r_bed_in} bed_min={bed_min}",
    )

    # 7. Room move during a fight abandons it.
    _place_char(conn, pid, bed_room)
    _place_char(conn, target_cid, bed_room)
    conn.execute("MATCH (c:Character {id: $id}) SET c.health = 100, c.temp_traits = '[]'", {"id": target_cid})
    r_f2 = fight_api.post_fight_start(
        fight_api.FightStartRequest(target_cid=target_cid, mode="fists")
    )
    st_before_move = fight_api.get_fight_state()
    # 7a. L2133: a walk the move refuses where he stands is no flight.
    _bad_code = None
    try:
        main.travel_to_room(main.TravelRequest(room_id="no_such_room_l2133"))
    except Exception as _bx:
        _bad_code = getattr(_bx, "status_code", None)
    check(
        "refused_walk_keeps_fight",
        _bad_code == 404 and fight_api.get_fight_state() is not None
        and main.character_locations.get(pid) == bed_room,
        f"code={_bad_code} st={fight_api.get_fight_state() is not None}",
    )
    mv_resp = main.travel_to_room(main.TravelRequest(room_id=other_room, trespass=True))
    st_after_move = fight_api.get_fight_state()
    check(
        "room_move_abandons_fight",
        bool(r_f2.get("ok"))
        and st_before_move is not None
        and mv_resp.get("room_id") == other_room
        and st_after_move is None,
        f"st_before={st_before_move is not None} mv_resp={mv_resp} st_after={st_after_move}",
    )

    # 8. Castle NPC whose LOCATED_IN is a Structure/Fortification (not a Room)
    #    is found via live character_locations, never overwritten by _synced_locations,
    #    and arm_wrestle refuses when target is in another room.
    struct_rows = rows(
        conn,
        "MATCH (s:LocationNode)-[:CONTAINS]->(r:LocationNode {id: $rid}) "
        "RETURN s.id ORDER BY s.id LIMIT 1",
        {"rid": bed_room},
    )
    struct_id = struct_rows[0][0] if struct_rows else ""
    if struct_id:
        conn.execute(
            "MATCH (c:Character {id: $cid})-[r:LOCATED_IN]->(:LocationNode) DELETE r",
            {"cid": target_cid},
        )
        conn.execute(
            "MATCH (c:Character {id: $cid}), (l:LocationNode {id: $sid}) "
            "CREATE (c)-[:LOCATED_IN]->(l)",
            {"cid": target_cid, "sid": struct_id},
        )
    _place_char(conn, pid, bed_room)
    main.character_locations[target_cid] = other_room
    aw_diff = fight_api.post_fight_arm_wrestle(
        fight_api.ArmWrestleRequest(target_cid=target_cid, wager=0)
    )
    main.character_locations[target_cid] = bed_room
    synced = fight_api._synced_locations(bed_room, pid, target_cid) or {}
    aw_same = fight_api.post_fight_arm_wrestle(
        fight_api.ArmWrestleRequest(target_cid=target_cid, wager=0)
    )
    check(
        "castle_npc_live_room_and_arm_wrestle_gate",
        fight_api._char_room_db(target_cid) is None
        and fight_api._char_room(target_cid) == bed_room
        and synced.get(target_cid) == bed_room
        and not aw_diff.get("ok")
        and bool(aw_same.get("ok")),
        f"aw_diff={aw_diff} aw_same={aw_same} synced={synced.get(target_cid)}",
    )

    # 9. Body loot/take/carry refuse unless the body lies in the player's room;
    #    carry moves the body to the chapel bier at once when in the room.
    from db import bodies
    bodies.configure(conn)
    bodies.lay(conn, target_cid, bed_room, de.now_abs(conn))
    # The pristine testbed has no chapel in any keep (no castle interior is
    # generated), so chapel resolution finds nothing. This check is about the
    # room gate and the immediate carry, not chapel lookup: where the world
    # offers no chapel, name the neighbouring room as the bier.
    if not bodies.chapel_bier_for_room(conn, bed_room)[0]:
        bodies.chapel_bier_for_room = lambda _c, _r: (other_room, "the probe bier")
    _place_char(conn, pid, other_room)
    loot_other = fight_api.get_body_loot(target_cid)
    take_other = fight_api.post_body_take(
        target_cid, fight_api.BodyTakeRequest(item_ids=["any_id"])
    )
    carry_other = fight_api.post_body_carry(target_cid)
    _place_char(conn, pid, bed_room)
    carry_same = fight_api.post_body_carry(target_cid)
    b_room_after, b_state_after, _ = fight_api._body_room_state(target_cid)
    check(
        "body_routes_room_gate_and_immediate_carry",
        loot_other == []
        and not take_other.get("ok")
        and not carry_other.get("ok")
        and bool(carry_same.get("ok"))
        and b_state_after == "bier"
        and bool(b_room_after),
        f"loot_other={loot_other} take_other={take_other} carry_other={carry_other} carry_same={carry_same} state={b_state_after}",
    )

    print(f"\nfight_api_probe: {len(PASSED)} passed, {len(FAILED)} failed")
    return 1 if FAILED else 0


if __name__ == "__main__":
    try:
        rc = run_probe()
    finally:
        if _CREATED_TMP and os.path.isdir(_CREATED_TMP):
            try:
                main.conn.close()
                main.db.close()
            except Exception:
                pass
            shutil.rmtree(_CREATED_TMP, ignore_errors=True)
    sys.exit(rc)
