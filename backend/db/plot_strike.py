"""C2 Part 1 — Plot strike execution, blade/night ambushes, and bloc/dues readers."""
from __future__ import annotations

import datetime, inspect, json, zlib
from db import (ages, arms, conditions, deeds, door_locks, door_state, dungeon, fight, finance_engine,
                justice_model, lieges, officer_missions, outfit_store, plots, roster, rumours, skills, temperament, word)

WAKE_AMBUSH_NOTE = "A boot scrapes the rushes in the dark. You wake to steel beside your bed."
BLOCKED_DOOR_NOTE = "In the night someone tried your door and could not pass. There are fresh scratches at the bolt."
SICKNESS_NOTE = "A sudden, violent sickness takes you in the gut."

_rows, _one = plots._rows, plots._one
_FIGHT_META: dict[str, dict] = {}
_HOOK_REGISTERED = False
_PICK_TRAITS = frozenset({"Thief", "Spy", "Schemer"})
_NIMBLE_TRAITS = frozenset({"Nimble", "Quick", "Dexterous"})
_CLUMSY_TRAITS = frozenset({"Clumsy", "Clubfooted", "Maimed", "One-Handed"})
_LIE_TRAITS = frozenset({"Deceitful", "Schemer", "Arbitrary"})
_COUNCIL_SEATS = ("chancellor", "marshal", "steward", "spymaster", "chaplain", "captain")

def _h01(key: str) -> float:
    return (zlib.crc32(str(key).encode("utf-8")) & 0xFFFFFFFF) / 4294967296.0

def _day_ord(conn, now_min: int = 0) -> int:
    if now_min and int(now_min) >= 1440:
        return int(now_min) // 1440
    try:
        row = _one(conn, "MATCH (g:GameState) RETURN g.current_date")
        if row and row[0] and hasattr(row[0], "toordinal"):
            return int(row[0].toordinal())
    except Exception:
        pass
    return int(now_min or 0) // 1440

def _resolve_player_id(conn) -> str:
    row = _one(conn, "MATCH (c:Character) WHERE 'Player' IN c.roles RETURN c.id ORDER BY c.id ASC LIMIT 1")
    return str(row[0]) if row and row[0] else ""

def _send_word_safe(conn, facts: list[str], subjects: list[str], origin_id: str = "",
                    kind: str = "news", bearer: str | None = None, at_minute: int | None = None) -> None:
    try:
        fn = getattr(word, "tok", None)
        tok0 = (fn(subjects[0]) if callable(fn) else f"{{{{cid:{subjects[0]}}}}}") if subjects else ""
        word.send_word(conn, facts=[f.replace("{t0}", tok0) if subjects else f for f in facts],
                       subjects=subjects, origin_id=origin_id, scope="auto",
                       kind=kind, bearer=bearer or None, at_minute=at_minute)
    except Exception:
        pass

def _char_info(conn, cid: str, now_min: int = 0) -> dict | None:
    if not cid:
        return None
    row = _one(conn, "MATCH (c:Character {id: $c}) RETURN coalesce(c.is_dead, false), c.roles, "
                     "c.visible_traits, c.hidden_traits, c.physical_traits, c.dob, "
                     "coalesce(c.council_of, ''), coalesce(c.serves_cid, '')", {"c": str(cid)})
    if not row:
        return None
    dob, age, dead = row[5], None, bool(row[0])
    if dob and hasattr(dob, "year"):
        try:
            grow = _one(conn, "MATCH (g:GameState) RETURN g.current_date")
            cur = grow[0] if grow and grow[0] and hasattr(grow[0], "year") else (
                datetime.date.fromordinal(int(now_min) // 1440) if now_min and int(now_min) >= 1440 else None)
            if cur is not None:
                age = cur.year - dob.year - ((cur.month, cur.day) < (dob.month, dob.day))
        except Exception:
            age = None
    return {
        "dead": dead, "alive": not dead, "age": age,
        "adult": (not dead) and (age is None or age >= ages.ADULT_AGE), "infant": ages.is_infant(age),
        "roles": [str(x) for x in (row[1] or []) if x], "vis": [str(x) for x in (row[2] or []) if x],
        "hid": [str(x) for x in (row[3] or []) if x], "phys": [str(x) for x in (row[4] or []) if x],
        "council_of": str(row[6] or ""), "serves_cid": str(row[7] or ""),
    }

def _is_alive(conn, cid: str) -> bool:
    return bool((inf := _char_info(conn, cid)) and inf["alive"])

def _imprisoned_set(conn, cids, day_ord: int) -> set[str]:
    """Held in cells/seat, guarded under house arrest, or under a live gaol sentence."""
    ids = sorted({str(c) for c in (cids or ()) if c})
    out: set[str] = set()
    try:
        celled = set(dungeon.celled_cids(conn) or ())
        housed = set(dungeon.house_arrest_cids(conn) or ())
        out |= {c for c in ids if c in celled or (c in housed and dungeon.is_guarded(conn, c))}
    except Exception:
        for c in ids:
            try:
                if dungeon.edge_of(conn, c):
                    out.add(c)
            except Exception:
                pass   # PRISONER_OF is a lazy table: absent until a war has run
    rest = [c for c in ids if c not in out]
    if rest and outfit_store.has_column(conn, "Character", "gaoled_until_day"):
        for cid, gd in _rows(conn, "MATCH (c:Character) WHERE c.id IN $ids RETURN c.id, coalesce(c.gaoled_until_day, 0) ORDER BY c.id ASC", {"ids": rest}):
            if int(gd or 0) > int(day_ord):
                out.add(str(cid))
    return out

def _member_cids(conn, members: list[dict], roles=("leader", "recruit"), alive_only: bool = True) -> list[str]:
    out = [str(m["cid"]) for m in (members or [])
           if m.get("cid") and m.get("role") in roles and (not alive_only or _is_alive(conn, str(m["cid"])))]
    if alive_only and out:
        jailed = _imprisoned_set(conn, out, _day_ord(conn))
        out = [c for c in out if c not in jailed]
    return out

def _is_poisoned(conn, cid: str) -> bool:
    return any((t.get("cond") or {}).get("kind") == "poison" for t in conditions.conditions_of(conn, cid))

def _char_fort(conn, cid: str, locations: dict | None = None) -> str:
    """The place (fort / settlement / village) a soul stands in NOW; "" when on the road or unplaced.
    SLEEPS_AT is the bed, which does not move when a lord rides out, so it is used only for a soul with no live room."""
    if word._lord_travelling(conn, cid):
        return ""
    room = str(locations[cid]) if isinstance(locations, dict) and locations.get(cid) else ""
    if not room:
        for rel in ("LOCATED_IN", "SLEEPS_AT"):
            row = _one(conn, f"MATCH (c:Character {{id: $c}})-[:{rel}]->(l:LocationNode) RETURN l.id ORDER BY l.id ASC LIMIT 1", {"c": str(cid)})
            if row and row[0]:
                room = str(row[0])
                break
    return str(word.place_of(conn, room) or "") if room else ""

def _resolve_target_room(conn, target_id: str, fort_id: str, locations: dict | None, now_min: int) -> str:
    """Where the target can be reached: his live room, his bed at night, else a room of the fort. "" if he is away."""
    if word._lord_travelling(conn, target_id):
        return ""
    if isinstance(locations, dict) and locations.get(target_id):
        return str(locations[target_id])
    hour = (int(now_min or 0) % 1440) // 60
    bed = _one(conn, "MATCH (c:Character {id: $c})-[:SLEEPS_AT]->(r:LocationNode) RETURN r.id ORDER BY r.id ASC LIMIT 1", {"c": str(target_id)})
    loc = _one(conn, "MATCH (c:Character {id: $c})-[:LOCATED_IN]->(l:LocationNode) RETURN l.id, l.type ORDER BY l.id ASC LIMIT 1", {"c": str(target_id)})
    if bed and bed[0] and loc and loc[0] and word.place_of(conn, str(loc[0])) != word.place_of(conn, str(bed[0])):
        return str(loc[0]) if str(loc[1] or "") == "Room" else ""   # he sleeps away from his own bed
    if (hour >= 22 or hour < 5) and bed and bed[0]:
        return str(bed[0])
    if loc and loc[0] and str(loc[1] or "") != "Structure":
        return str(loc[0])
    if bed and bed[0]:
        return str(bed[0])
    if fort_id:
        rm = _one(conn, "MATCH (f:LocationNode {id: $f})-[:CONTAINS]->(s:LocationNode)-[:CONTAINS]->(r:LocationNode) "
                        "WHERE s.type = 'Structure' AND r.type = 'Room' RETURN r.id ORDER BY r.id ASC LIMIT 1", {"f": str(fort_id)})
        return str(rm[0]) if rm and rm[0] else ""
    return ""

def _save_detail(conn, plot_id: str, detail_obj: dict, now_min: int) -> None:
    raw = json.dumps(detail_obj or {}, sort_keys=True, separators=(",", ":"))
    conn.execute("MATCH (p:PlotNode {id: $pid}) SET p.detail = $d, p.last_step_min = $m",
                 {"pid": str(plot_id), "d": raw, "m": int(now_min or 0)})

def _finish_plot(conn, plot_id: str, detail_obj: dict, updates: dict, state: str, now_min: int) -> None:
    detail_obj.update(updates)
    _save_detail(conn, plot_id, detail_obj, now_min)
    plots.set_state(conn, plot_id, state, now_min=int(now_min))

def _teach_plotters(conn, cids: list[str], target_id: str, deed_id: str | None, now_min: int) -> None:
    if not deed_id:
        return
    p_map = {str(c): ("approving", "plotter") for c in cids if c and str(c) != target_id}
    sctx = {"preset": p_map}
    for mcid in p_map:
        deeds.learn(conn, mcid, deed_id, "did", int(now_min), feel=False, queue=False, sctx=sctx)

def _in_fight(conn, cid: str) -> bool:
    fn = getattr(fight, "active_fight_of", None)
    if callable(fn):
        return fn(cid) is not None
    cur = fight.current(conn)
    return bool(cur and not cur.get("ended") and cid in (cur.get("fighters") or {}))

def _in_parley(conn) -> bool:
    try:
        row = _one(conn, "MATCH (g:GameState) RETURN coalesce(g.current_mode, 'solo')")
        if not row or str(row[0] or "solo") != "parley":
            return False
        import mainref
        m = mainref.live_main()
        return not (m is not None and hasattr(m, "active_parley_members") and not (m.active_parley_members or set()))
    except Exception:
        return False

def _abroad_set(conn) -> set[str]:
    try:
        return {str(x) for x in (officer_missions.abroad_cids(conn) or set()) if x}
    except Exception:
        return set()

def _blade_attackers(conn, fort_id: str, leader_id: str, members: list[dict], locations: dict | None, now_min: int) -> list[str]:
    from db import plot_keep
    abroad, ranked = _abroad_set(conn), []
    jailed = _imprisoned_set(conn, [m.get("cid") for m in members or []], _day_ord(conn, now_min))
    for m in members or []:
        cid = str(m.get("cid") or "")
        if m.get("role") not in ("leader", "recruit") or not cid or cid in abroad:
            continue
        if cid in jailed:
            continue
        info = _char_info(conn, cid, now_min)
        if not info or not info["adult"] or (fort_id and _char_fort(conn, cid, locations) != fort_id):
            continue
        martial, bjob = int(skills.skill_of(conn, cid, "martial")), str(m.get("job") or "") == "blade"
        if cid == leader_id or bjob or martial >= 6 or bool(plot_keep._role_keys(info["roles"]) & plot_keep.BLADE_ROLES):
            ranked.append((0 if bjob else 1, -martial, 0 if cid == leader_id else 1, cid))
    ranked.sort()
    return [cid for _, _, _, cid in ranked]

def _can_breach_room(conn, plot_id: str, target_room: str, attacker_cids: list[str], member_cids: list[str],
                     locations: dict | None, now_min: int, fort_id: str = "", *,
                     jobs: dict | None = None, roll: bool = True) -> tuple[bool, str]:
    """Can the plot's souls pass the doors into target_room? The door law (door_locks.door_verdict) answers for every
    conspirator: an owner/consort/attendant tie, a key, a bolt thrown, the night bar of an owner abed, a sitting hall.
    roll=False is the read-only question: a lockpicker's hash roll is made only when the strike really tries (roll=True)."""
    from db import plot_keep
    if not target_room:
        return (False, "no_target_room")
    r_row = _one(conn, "MATCH (l:LocationNode {id: $r}) RETURN l.type", {"r": str(target_room)})
    if not r_row or str(r_row[0] or "") != "Room":
        return (True, "open")
    mem_list = [str(c) for c in dict.fromkeys(list(attacker_cids or []) + list(member_cids or [])) if c]
    if isinstance(locations, dict) and any(locations.get(c) == target_room and _is_alive(conn, c) for c in mem_list):
        return (True, "insider_in_room")
    exits = door_locks._room_exits(conn, target_room)
    if not exits:
        return (True, "open")
    try:
        states = door_state._load(conn)
    except Exception:
        states = None
    day = _day_ord(conn, now_min)
    jailed = _imprisoned_set(conn, mem_list, day)
    infos = {c: _char_info(conn, c, now_min) for c in mem_list if c not in jailed}
    here = {c: inf for c, inf in infos.items() if inf and inf["alive"] and not (fort_id and _char_fort(conn, c, locations) != fort_id)}
    has_chamber_key = any(plot_keep._role_keys(inf["roles"]) & plot_keep.CHAMBER_KEY_ROLES for inf in here.values())
    approaches = [
        (other, is_rm) for other, is_rm, _lk in exits
        if not is_rm or any(o2 != target_room for o2, _, _ in door_locks._room_exits(conn, other))
        or (isinstance(locations, dict) and any(locations.get(c) == other for c in mem_list))
    ] or [(o, r) for o, r, _ in exits]
    locked_doors, saw_bolt, saw_bar = [], False, False
    for other, _is_room in approaches:
        if door_state.bolted_against(conn, other, target_room, int(now_min), states=states):
            saw_bolt = True
            continue
        kinds = set()
        for c in here:
            ok, _note, _knock, kind = door_locks.door_verdict(conn, {"id": c}, target_room, int(now_min), locations=locations, from_room=other)
            if ok:
                return (True, "open")
            kinds.add(kind)
        # A key or a pick answers IRON only. door_verdict reports the lock first, so a locked chamber with its
        # owner abed is ALSO barred from within - and a bar has no keyhole (the door law): neither the steward's
        # key nor a pick lifts it. Only a soul the bar itself admits (door_verdict above) or one already inside.
        if kinds == {door_locks.LOCK} and not _bar_behind_lock(conn, target_room, now_min, locations, list(here)):
            locked_doors.append(str(other))
        else:
            saw_bar = saw_bar or bool(kinds & {door_locks.NIGHT_BAR, door_locks.PRIVACY, door_locks.LOCK})
    if locked_doors:
        if has_chamber_key:
            return (True, "insider_key")
        pickers = []
        for c, inf in here.items():
            intr = int(skills.skill_of(conn, c, "intrigue"))
            if (jobs or {}).get(c) == "lockpick" or intr >= 9 or "Deceitful" in (set(inf["vis"]) | set(inf["hid"])) or (set(inf["hid"]) & _PICK_TRAITS):
                pickers.append((-intr, c, inf))
        if not pickers:
            return (False, "door_locked")
        if not roll:
            return (True, "lockpick_possible")
        pickers.sort(key=lambda x: (x[0], x[1]))
        p_info = pickers[0][2]
        lk = _one(conn, "MATCH (a:LocationNode {id: $a})-[r:CONNECTS_TO]-(b:LocationNode {id: $b}) "
                        "WHERE coalesce(r.locked, false) RETURN coalesce(r.lock_dc, 12) ORDER BY r.lock_dc ASC LIMIT 1",
                  {"a": locked_doors[0], "b": str(target_room)})
        dc = int(lk[0] if lk and lk[0] is not None else 12)
        all_tr = set(p_info["vis"]) | set(p_info["hid"]) | set(p_info["phys"])
        p_pick = justice_model.lockpick_p(dc, nimble=bool(all_tr & _NIMBLE_TRAITS), clumsy=bool(all_tr & _CLUMSY_TRAITS))
        return (True, "picked_lock") if _h01(f"{plot_id}|lock|{day}") < p_pick else (False, "lockpick_failed")
    return (False, "door_bolted" if saw_bolt else ("door_barred" if saw_bar else "door_sealed"))

def _bar_behind_lock(conn, room_id: str, now_min: int, locations: dict | None, cids: list[str]) -> bool:
    """Would the owner's night bar refuse every one of `cids`, lock aside? door_verdict's own bar test (a barred
    chamber kind, an owner inside, the household abed, no owner/consort/lover/attendant tie), which it never reaches
    when the iron lock answers first."""
    row = door_locks._room_row(conn, room_id)
    if not row:
        return False
    blob, now_i = row["blob"], int(now_min)
    role = blob.get("room_role", "")
    owners = door_locks._with_renters(conn, room_id, row["name"], role,
                                      [c for c in (blob.get("owner_cids") or []) if c], now_i)
    if role not in door_locks.BARRED_KINDS or not owners or not door_locks._sleep_hours(now_i):
        return False
    if door_locks._owners_inside(conn, owners, room_id, locations) == 0:
        return False
    for c in cids:
        if c in owners:
            return False
        sv = _one(conn, "MATCH (c:Character {id: $c}) RETURN c.serves_cid", {"c": c})
        if sv and sv[0] in owners and int(blob.get("privacy") or 0) >= 3:
            return False
        for o in owners:
            tie = _one(conn, "MATCH (a:Character {id: $a})-[r:IS_LOVER|CONCUBINE_OF|MARRIED_TO]-(b:Character {id: $b}) "
                             "RETURN count(r)", {"a": c, "b": o})
            if tie and int(tie[0] or 0) > 0 and (locations is None or locations.get(o) == room_id):
                return False
    return True


def _jobs_of(members: list[dict]) -> dict[str, str]:
    return {str(m["cid"]): str(m.get("job") or "") for m in (members or []) if m.get("cid")}

def _is_councillor_of(conn, cid: str, lord_cid: str) -> bool:
    info = _char_info(conn, cid)
    return bool(info and info["alive"] and (
        info["council_of"] == lord_cid or any(officer_missions.seat_holder(conn, lord_cid, s) == cid for s in _COUNCIL_SEATS)))

def _is_vassal_or_payer_of(conn, cid: str, lord_cid: str, fort_id: str) -> bool:
    info = _char_info(conn, cid)
    if not cid or not lord_cid or cid == lord_cid or not info or not info["alive"]:
        return False
    try:
        if lieges.liege_of(conn, cid) == lord_cid:
            return True
    except Exception:
        pass
    if _one(conn, "MATCH (v:Character {id: $v})-[:HOLDS_TITLE]->(vt:TitleNode)-[:DE_FACTO_VASSAL_OF]->"
                  "(:TitleNode)<-[:HOLDS_TITLE]-(l:Character {id: $l}) RETURN vt.id ORDER BY vt.id ASC LIMIT 1",
            {"v": str(cid), "l": str(lord_cid)}):
        return True
    if info["council_of"] == lord_cid or info["serves_cid"] == lord_cid:
        return True
    return bool(fort_id and (not (cf := _char_fort(conn, cid, None)) or cf == fort_id))

def _pick_court_gossips(conn, fort_id: str, target_id: str, exclude_cids: set[str],
                        plot_id: str, day_ord: int, *, lo: int = 2, hi: int = 4) -> list[str]:
    pool: list[str] = []
    if fort_id:
        pool = [str(rec.get("id") or "") for rec in roster.fort_roster(conn, fort_id, include_dead=False, deep=True)]
    if not pool:
        pool = [str(cid or "") for (cid,) in _rows(
            conn, "MATCH (c:Character) WHERE coalesce(c.is_dead, false) = false RETURN c.id ORDER BY c.id ASC LIMIT 40")]
    pool = [c for c in set(pool) if c and c != target_id and c not in exclude_cids and (_char_info(conn, c) or {}).get("adult")]
    pool.sort(key=lambda c: (_h01(f"{plot_id}|gossip|{day_ord}|{c}"), c))
    want = lo + (zlib.crc32(f"{plot_id}|gcount|{day_ord}".encode("utf-8")) % max(1, hi - lo + 1))
    return pool[:want]

NEW_KINDS = ("depose", "betray")      # C8 kinds: struck by their own engine, never by the keep's blade/poison code

def _release_leader(conn, leader_id: str, now_min: int) -> None:
    if conn is None or not leader_id or not _is_alive(conn, leader_id):
        return
    try:
        from db import affect as _aff
        _aff.comfort(conn, str(leader_id), "release", now_min=int(now_min or 0), grudge=True)
    except Exception as exc:
        print(f"[affect] plot strike release skipped: {exc}")

def strike_new_kind(conn, plot: dict, now_min: int, *, events_out: list | None = None,
                    locations: dict | None = None) -> dict:
    """ONE dispatch for every strike path (keep, the player's remote strike, the off-screen court pass): kind 'depose' ->
    plot_depose.strike_depose, kind 'betray' -> plot_betray.strike_betray (absent module = unsupported, plot waits).
    A result with deferred True means nothing happened and the plot waits ('needs_scene' = a coup on the player with no
    landed backer: left waiting, said so)."""
    pid, kind, res = str(plot.get("id") or ""), str(plot.get("kind") or ""), None
    if kind == "depose":
        from db import plot_depose
        res = plot_depose.strike_depose(conn, pid, int(now_min), events_out=events_out)
    elif kind == "betray":
        try:
            from db import plot_betray
        except ImportError:
            plot_betray = None
        fn = getattr(plot_betray, "strike_betray", None)
        if callable(fn):
            res = fn(conn, pid, int(now_min), events_out=events_out, locations=locations)
    if res is None:
        return {"ok": False, "reason": "unsupported_plot", "plot_id": pid, "deferred": True}
    if not res.get("deferred") and (res.get("ok") or res.get("state") in ("succeeded", "failed", "exposed", "struck")):
        _release_leader(conn, str(plot.get("leader_id") or ""), now_min)
    return res

def can_strike_now(conn, fort_id: str, plot: dict, members: list[dict],
                   locations: dict | None, player_id: str, now_min: int) -> tuple[bool, str]:
    from db import plot_keep
    if not plot or plot.get("state") != "ripe":
        return (False, "not_ripe")
    if not plot_keep.is_c2_plot(plot):
        return (False, "not_c2_plot")
    detail_obj, day_ord = dict(plot.get("detail_obj") or {}), _day_ord(conn, now_min)
    if int(detail_obj.get("last_strike_try_day") or 0) == day_ord:
        return (False, "already_tried_today")
    leader_id, target_id = str(plot.get("leader_id") or ""), str(plot.get("target_id") or "")
    fort_s, pid = str(fort_id or plot.get("court_id") or ""), str(player_id or _resolve_player_id(conn))
    if not _is_alive(conn, leader_id):
        return (False, "leader_dead")
    if not _is_alive(conn, target_id):
        return (False, "target_dead")
    active_cids = _member_cids(conn, members, ("leader", "recruit"))
    if not active_cids:
        return (False, "no_conspirators")
    all_member_cids = set(_member_cids(conn, members, ("leader", "recruit", "supporter"), alive_only=False))
    kind, aim = str(plot.get("kind") or ""), str(plot.get("aim") or "")
    if kind in NEW_KINDS:
        # C8: the kind's own engine (plot_depose / plot_betray) decides at the strike; it may defer (nothing happens)
        return (True, f"{kind}_ready")
    if kind == "kill":
        if target_id in _abroad_set(conn) or (fort_s and _char_fort(conn, target_id, locations) != fort_s):
            return (False, "target_away")
        if aim == "poison":
            if _is_poisoned(conn, target_id):
                return (False, "already_poisoned")
            return (True, "poison_ready") if any(plot_keep.has_food_access(conn, c, target_id, fort_s) for c in active_cids) else (False, "no_food_access")
        if aim != "blade":
            return (False, "unsupported_plot")
        attackers = _blade_attackers(conn, fort_s, leader_id, members, locations, now_min)
        if not attackers:
            return (False, "no_attackers")
        target_room = _resolve_target_room(conn, target_id, fort_s, locations, now_min)
        if not target_room:
            return (False, "no_target_room")
        non_conspirators = [
            str(cid) for cid, rm in (locations.items() if isinstance(locations, dict) else ())
            if rm == target_room and cid != target_id and cid not in all_member_cids
            and (inf := _char_info(conn, cid, now_min)) and inf["alive"] and not inf["infant"]
        ]
        if target_id == pid:
            if not _in_fight(conn, pid) and not _in_parley(conn) and not non_conspirators:
                if _can_breach_room(conn, str(plot["id"]), target_room, attackers, active_cids, locations, now_min,
                                    fort_id=fort_s, jobs=_jobs_of(members), roll=False)[0]:
                    return (True, "ambush_now")
            return (False, "awaiting_sleep") if detail_obj.get("armed_night_ambush") else (True, "arm_night")
        if _in_fight(conn, target_id):
            return (False, "target_in_fight")
        if len(non_conspirators) > 1:
            return (False, "too_crowded")
        ok, why = _can_breach_room(conn, str(plot["id"]), target_room, attackers, active_cids, locations, now_min,
                                   fort_id=fort_s, jobs=_jobs_of(members), roll=False)
        return (True, "breach_ready") if ok else (False, why)
    if (kind, aim) == ("undermine", "council"):
        from db import household_roles
        lords = {target_id, str(household_roles.lord_of_keep(conn, fort_s) or "")} - {""}
        return (True, "council_ready") if any(_is_councillor_of(conn, c, l) for c in all_member_cids for l in lords) else (False, "no_councillor")
    if (kind, aim) == ("undermine", "dues"):
        return (True, "dues_ready") if any(_is_vassal_or_payer_of(conn, c, target_id, fort_s) for c in all_member_cids) else (False, "no_payers")
    if (kind, aim) == ("undermine", "slander"):
        return (True, "slander_ready") if _pick_court_gossips(conn, fort_s, target_id, all_member_cids, str(plot["id"]), day_ord, lo=1, hi=1) else (False, "no_gossips")
    return (False, "unsupported_plot")

def _ensure_fight_hook() -> None:
    global _HOOK_REGISTERED
    if not _HOOK_REGISTERED and callable(getattr(fight, "add_end_hook", None)):
        fight.add_end_hook(on_fight_ended)
        _HOOK_REGISTERED = True

def _is_defender_ally(conn, cid: str, target_id: str) -> bool:
    from db import plot_keep
    from db.household_generator import _close_kin
    info = _char_info(conn, cid)
    if not info or not info["alive"]:
        return False
    if info["serves_cid"] == target_id or info["council_of"] == target_id or bool(plot_keep._role_keys(info["roles"]) & plot_keep.BLADE_ROLES):
        return True
    if _close_kin(conn, str(cid), str(target_id)) or _one(
            conn, "MATCH (a:Character {id: $a})-[:MARRIED_TO]-(b:Character {id: $b}) RETURN a.id ORDER BY a.id ASC LIMIT 1",
            {"a": str(cid), "b": str(target_id)}):
        return True
    op = _one(conn, "MATCH (a:Character {id: $a})-[r:OPINION_OF]->(b:Character {id: $b}) RETURN coalesce(r.score, 0) ORDER BY r.score DESC LIMIT 1",
              {"a": str(cid), "b": str(target_id)})
    return bool(op and int(op[0] or 0) >= 20)

def _launch_blade_ambush(conn, fort_id: str, plot: dict, members: list[dict], now_min: int, *,
                         locations: dict | None = None, player_id: str = "",
                         events_out: list | None = None, night_wake: bool = False) -> dict:
    _ensure_fight_hook()
    plot_id, leader_id, target_id = str(plot["id"]), str(plot["leader_id"]), str(plot["target_id"])
    fort_s, detail_obj = str(fort_id or plot.get("court_id") or ""), dict(plot.get("detail_obj") or {})
    target_room = _resolve_target_room(conn, target_id, fort_s, locations, now_min)
    attackers = _blade_attackers(conn, fort_s, leader_id, members, locations, now_min)[:3]
    if not target_room or not attackers:
        return {"ok": False, "reason": "no_attackers", "plot_id": plot_id}
    all_member_cids = set(_member_cids(conn, members, ("leader", "recruit", "supporter"), alive_only=False))
    defenders, non_conspirators = [target_id], []
    for cid, rm in (sorted(locations.items()) if isinstance(locations, dict) else ()):
        if rm == target_room and cid != target_id and cid not in all_member_cids and (_char_info(conn, cid, now_min) or {}).get("adult"):
            non_conspirators.append(str(cid))
            if _is_defender_ally(conn, str(cid), target_id):
                defenders.append(str(cid))
    # Move attackers in LIVE memory only — never rewrite Character LOCATED_IN to a Room.
    loc_map = locations if isinstance(locations, dict) else {}
    saved_locs = {a: loc_map.get(a) for a in attackers}
    for a in attackers:
        loc_map[a] = target_room
    for d in defenders:
        loc_map.setdefault(d, target_room)
    try:
        import move_engine
        if getattr(move_engine, "_get_locations", None) is not None:
            for a in attackers:
                move_engine.set_npc_live(a, target_room)
    except Exception:
        pass
    try:
        from db import idle_engine
        if callable(getattr(idle_engine, "mark_moved", None)):
            idle_engine.mark_moved()
    except Exception:
        pass
    weapons = {a: ("knife" if (w := arms.weapon_of(conn, a)) in ("fists", "bite", "") else w) for a in attackers}
    def_aim = "escape" if "escape" in getattr(fight, "VALID_AIMS", ()) else "defend"
    aims = {a: "kill" for a in attackers} | {d: (def_aim if d == target_id else "subdue") for d in defenders}
    f_kind = "murder" if "murder" in getattr(fight, "VALID_KINDS", ()) else "steel"
    surprise, prev_detail = ("a" if (night_wake or not non_conspirators) else ""), dict(detail_obj)
    # CRITICAL ORDERING: set 'struck' BEFORE fight.start; roll back to 'ripe' on failure.
    _finish_plot(conn, plot_id, detail_obj, {"armed_night_ambush": False, "struck_min": int(now_min),
                                             "ambush_room": target_room, "attackers": list(attackers)}, "struck", now_min)
    note_idx = len(events_out) if (night_wake and events_out is not None) else None
    if note_idx is not None and events_out is not None:
        events_out.append(WAKE_AMBUSH_NOTE)
    meta = {"plot_id": plot_id, "target_id": target_id}
    start_kw: dict = {"kind": f_kind, "room_id": target_room, "now_min": int(now_min), "aims": aims,
                      "weapons": weapons, "surprise": surprise, "locations": loc_map, "events_out": events_out}
    if "meta" in inspect.signature(fight.start).parameters:
        start_kw["meta"] = meta
    try:
        res = fight.start(conn, attackers, defenders, **start_kw)
    except Exception as exc:
        res = {"ok": False, "reason": f"fight_error:{exc}"}
    if not res or not res.get("ok"):
        if note_idx is not None and events_out is not None and len(events_out) > note_idx and events_out[note_idx] == WAKE_AMBUSH_NOTE:
            events_out.pop(note_idx)
        for a, old_rm in saved_locs.items():
            loc_map.pop(a, None) if old_rm is None else loc_map.__setitem__(a, old_rm)
        _save_detail(conn, plot_id, prev_detail, now_min)
        plots.set_state(conn, plot_id, "ripe", now_min=int(now_min))
        return {"ok": False, "reason": str((res or {}).get("reason") or "fight_start_failed"), "plot_id": plot_id}
    fid = str(res.get("fight_id") or "")
    if fid:
        _FIGHT_META[fid] = dict(meta)
        detail_obj["fight_id"] = fid
        _save_detail(conn, plot_id, detail_obj, now_min)
    if res.get("ended") and isinstance(res.get("outcome"), dict) and not callable(getattr(fight, "add_end_hook", None)):
        out_copy = dict(res["outcome"])
        out_copy.setdefault("meta", dict(meta))
        on_fight_ended(conn, out_copy, int(now_min), events_out=events_out, locations=loc_map)
    return {"ok": True, "outcome": "blade_ambush", "plot_id": plot_id, "fight_id": fid,
            "ended": bool(res.get("ended")), "room_id": target_room, "attackers": attackers, "defenders": defenders,
            "state": res.get("state"), "interactive": bool(res.get("interactive"))}

def strike_plot(conn, fort_id: str, plot_id: str, now_min: int, *,
                locations: dict | None = None, player_id: str = "", events_out: list | None = None) -> dict:
    from db import plot_keep
    pid, plot = str(player_id or _resolve_player_id(conn)), plots.get_plot(conn, plot_id)
    if not plot:
        return {"ok": False, "reason": "no_plot", "plot_id": str(plot_id or "")}
    if plot.get("state") != "ripe":
        return {"ok": False, "reason": "not_ripe", "plot_id": str(plot_id)}
    if not plot_keep.is_c2_plot(plot):
        return {"ok": False, "reason": "not_c2_plot", "plot_id": str(plot_id)}
    fort_s, members = str(fort_id or plot.get("court_id") or ""), plots.members_of(conn, plot_id)
    detail_obj, day_ord = dict(plot.get("detail_obj") or {}), _day_ord(conn, now_min)
    ok, why = can_strike_now(conn, fort_s, plot, members, locations, pid, now_min)
    if not ok:
        if why == "lockpick_failed":
            detail_obj["last_strike_try_day"] = day_ord
            _save_detail(conn, plot_id, detail_obj, now_min)
        return {"ok": False, "reason": why, "plot_id": str(plot_id)}
    leader_id, target_id, kind, aim = str(plot["leader_id"]), str(plot["target_id"]), str(plot["kind"]), str(plot["aim"])
    if kind in NEW_KINDS:
        res = strike_new_kind(conn, plot, now_min, events_out=events_out, locations=locations)
        return {**res, "plot_id": str(plot_id)}
    jobs = _jobs_of(members)
    if why in ("ambush_now", "breach_ready"):   # the read-only check passed a lockpick unrolled: roll it only now
        tr = _resolve_target_room(conn, target_id, fort_s, locations, now_min)
        bok, bwhy = _can_breach_room(conn, plot_id, tr, _blade_attackers(conn, fort_s, leader_id, members, locations, now_min),
                                     _member_cids(conn, members, ("leader", "recruit")), locations, now_min, fort_id=fort_s, jobs=jobs, roll=True)
        if not bok:
            if bwhy == "lockpick_failed":
                detail_obj["last_strike_try_day"] = day_ord
                _save_detail(conn, plot_id, detail_obj, now_min)
            return {"ok": False, "reason": bwhy, "plot_id": str(plot_id)}
    if why == "arm_night":
        detail_obj.update({"armed_night_ambush": True, "armed_at_min": int(now_min)})
        _save_detail(conn, plot_id, detail_obj, now_min)
        return {"ok": True, "outcome": "armed_night", "reason": "arm_night", "plot_id": str(plot_id)}
    if kind == "kill":
        if aim == "poison":
            live = set(_member_cids(conn, members, ("leader", "recruit")))
            active = [m for m in members if str(m.get("cid") or "") in live and m.get("role") in ("leader", "recruit")]
            if _is_poisoned(conn, target_id):
                return {"ok": False, "reason": "already_poisoned", "plot_id": str(plot_id)}
            eligible = [m for m in active if plot_keep.has_food_access(conn, str(m["cid"]), target_id, fort_s)]
            if not eligible:
                return {"ok": False, "reason": "no_food_access", "plot_id": str(plot_id)}
            eligible.sort(key=lambda m: (0 if str(m.get("job") or "") == "food" else 1, 0 if str(m["cid"]) != leader_id else 1,
                                         -int(skills.skill_of(conn, str(m["cid"]), "intrigue")), str(m["cid"])))
            poisoner_cid = str(eligible[0]["cid"])
            doom_day = day_ord + 4 + (zlib.crc32(f"{plot_id}|doom".encode("utf-8")) % 3)
            cond = conditions.add(conn, target_id, "poison", 4, int(now_min), source="sickness",
                                  detail="a sudden, violent sickness", by=poisoner_cid, hp_cost=50, doom_day=doom_day)
            partners = [leader_id] if leader_id and leader_id != poisoner_cid else []
            poison_did = deeds.record(conn, "poison", poisoner_cid, partner_ids=partners, victim_id=target_id,
                                      fort_id=fort_s, minute=int(now_min), ref_id=str(plot_id), teach_doers=False)
            _teach_plotters(conn, [str(m["cid"]) for m in active], target_id, poison_did, now_min)
            _finish_plot(conn, plot_id, detail_obj, {"poison_deed_id": str(poison_did or ""), "poisoner_cid": poisoner_cid,
                                                     "doom_day": int(doom_day), "struck_min": int(now_min)}, "succeeded", now_min)
            _release_leader(conn, leader_id, now_min)
            if target_id == pid:
                if events_out is not None:
                    events_out.append(SICKNESS_NOTE)
            elif pid:
                _send_word_safe(conn, ["{t0} has been taken by a sudden, violent sickness."], [target_id],
                                origin_id=fort_s, kind="sickness", at_minute=int(now_min))
            return {"ok": True, "outcome": "poisoned", "plot_id": str(plot_id), "poisoner_cid": poisoner_cid,
                    "deed_id": str(poison_did or ""), "doom_day": int(doom_day), "cond": cond}
        return _launch_blade_ambush(conn, fort_s, plot, members, now_min, locations=locations, player_id=pid, events_out=events_out)
    if (kind, aim) == ("undermine", "council"):
        until_day = day_ord + int(plot_keep.COUNCIL_BLOC_DAYS)
        _finish_plot(conn, plot_id, detail_obj, {"bloc_active": True, "bloc_until_day": int(until_day), "struck_min": int(now_min)}, "succeeded", now_min)
        _release_leader(conn, leader_id, now_min)
        return {"ok": True, "outcome": "council_bloc", "plot_id": str(plot_id), "bloc_until_day": int(until_day)}
    if (kind, aim) == ("undermine", "dues"):
        until_day = day_ord + int(plot_keep.WITHHELD_DUES_DAYS)
        _finish_plot(conn, plot_id, detail_obj, {"dues_active_until_day": int(until_day), "struck_min": int(now_min)}, "succeeded", now_min)
        _release_leader(conn, leader_id, now_min)
        try:
            sync_withheld_dues_state(conn, day_ord)
        except Exception:
            pass
        if target_id == pid:
            _send_word_safe(conn, ["{t0} has sent less than is owed of the customary dues."], [leader_id], origin_id=fort_s,
                            kind="dues_shortfall", bearer=officer_missions.seat_holder(conn, pid, "steward"), at_minute=int(now_min))
        return {"ok": True, "outcome": "withhold_dues", "plot_id": str(plot_id), "dues_active_until_day": int(until_day)}
    if (kind, aim) == ("undermine", "slander"):
        plotters = _member_cids(conn, members, ("leader", "recruit"))
        all_member_cids = set(_member_cids(conn, members, ("leader", "recruit", "supporter"), alive_only=False))
        candidates: dict[str, dict] = {}
        for pcid in plotters:
            for d in deeds.known_by(conn, pcid, limit=None):
                did = str(d.get("id") or "")
                if did and did not in candidates and not d.get("rumour") and not d.get("absolved") and deeds.is_shameful(d):
                    if any(c == target_id and r in ("actor", "partner") for c, r in deeds.involved(conn, did)):
                        if not any(v == "moot" for _, v, _ in deeds.knowers(conn, did)):
                            candidates[did] = d
        if candidates:
            ranked = sorted(candidates.values(), key=lambda d: (-int(d.get("severity") or 0), -int(d.get("minute") or 0), str(d["id"])))
            best_id = str(ranked[0]["id"])
            gossips = _pick_court_gossips(conn, fort_s, target_id, all_member_cids, str(plot_id), day_ord, lo=2, hi=4)
            for gcid in gossips:
                deeds.learn(conn, gcid, best_id, "told", int(now_min), source=leader_id)
            _finish_plot(conn, plot_id, detail_obj, {"slander_deed_id": best_id, "slander_true": True, "struck_min": int(now_min)}, "succeeded", now_min)
            _release_leader(conn, leader_id, now_min)
            return {"ok": True, "outcome": "slander_true", "plot_id": str(plot_id), "deed_id": best_id, "gossips": gossips}
        l_info = _char_info(conn, leader_id) or {"vis": [], "hid": []}
        if int(temperament.values_of(conn, leader_id).get("honour", 0) or 0) > -15 and not ((set(l_info["vis"]) | set(l_info["hid"])) & _LIE_TRAITS):
            plots.set_state(conn, plot_id, "abandoned", now_min=int(now_min))
            _release_leader(conn, leader_id, now_min)
            return {"ok": False, "reason": "honour_forbids_lie", "outcome": "abandoned", "plot_id": str(plot_id)}
        inv_kinds = list(rumours._inventable_kinds() or ["theft", "slander", "embezzlement"])
        r_kind = inv_kinds[zlib.crc32(f"{plot_id}|rkind".encode("utf-8")) % len(inv_kinds)]
        rid = rumours.mint(conn, r_kind, [(target_id, "actor")], origin="planted", by=leader_id,
                           minute=int(now_min), place_id=fort_s, fort_id=fort_s)
        for pcid in (plotters if rid else ()):
            deeds.learn(conn, pcid, rid, "did", int(now_min), feel=False, queue=False)
        gossips = _pick_court_gossips(conn, fort_s, target_id, all_member_cids, str(plot_id), day_ord, lo=1, hi=3)
        for gcid in (gossips if rid else ()):
            deeds.learn(conn, gcid, rid, "told", int(now_min), source=leader_id)
        slander_did = deeds.record(conn, "slander", leader_id, partner_ids=[c for c in plotters if c != leader_id],
                                   victim_id=target_id, fort_id=fort_s, minute=int(now_min), ref_id=str(plot_id), teach_doers=False)
        _teach_plotters(conn, plotters, target_id, slander_did, now_min)
        _finish_plot(conn, plot_id, detail_obj, {"rumour_deed_id": str(rid or ""), "slander_deed_id": str(slander_did or ""),
                                                 "slander_true": False, "struck_min": int(now_min)}, "succeeded", now_min)
        _release_leader(conn, leader_id, now_min)
        return {"ok": True, "outcome": "slander_planted", "plot_id": str(plot_id),
                "rumour_id": str(rid or ""), "deed_id": str(slander_did or ""), "gossips": gossips}
    return {"ok": False, "reason": "unsupported_plot", "plot_id": str(plot_id)}

def on_fight_ended(conn, outcome: dict, now_min: int, events_out: list | None = None, locations: dict | None = None) -> None:
    from db import plot_keep
    if not isinstance(outcome, dict):
        return
    fid = str(outcome.get("fight_id") or "")
    stored = _FIGHT_META.pop(fid, None) if fid else None
    meta = outcome["meta"] if isinstance(outcome.get("meta"), dict) else stored
    plot_id = str((meta or {}).get("plot_id") or "")
    if not plot_id and fid:
        for (cand_id,) in _rows(conn, "MATCH (p:PlotNode) WHERE p.state = 'struck' RETURN p.id ORDER BY p.id ASC"):
            cp = plots.get_plot(conn, str(cand_id))
            if cp and str((cp.get("detail_obj") or {}).get("fight_id") or "") == fid:
                plot_id, meta = str(cand_id), {"plot_id": str(cand_id), "target_id": str(cp.get("target_id") or "")}
                break
    plot = plots.get_plot(conn, plot_id) if plot_id else None
    if not plot or plot.get("state") != "struck":
        return
    target_id = str((meta or {}).get("target_id") or plot.get("target_id") or "")
    leader_id, room_id, player_id = str(plot.get("leader_id") or ""), str(outcome.get("room_id") or ""), _resolve_player_id(conn)
    fighters = outcome.get("fighters") if isinstance(outcome.get("fighters"), dict) else {}
    member_cids = {str(m["cid"]) for m in plots.members_of(conn, plot_id) if m.get("cid")}
    t_fighter = fighters.get(target_id) if isinstance(fighters.get(target_id), dict) else {}
    target_dead = bool(t_fighter.get("dead")) or not _is_alive(conn, target_id)
    witnesses = [
        str(cid) for cid, finfo in sorted(fighters.items())
        if isinstance(finfo, dict) and finfo.get("side") == "b" and not finfo.get("dead") and cid not in member_cids and _is_alive(conn, cid)
    ]
    if isinstance(locations, dict) and room_id:
        for cid, rm in sorted(locations.items()):
            if rm == room_id and cid not in member_cids and cid not in witnesses and (inf := _char_info(conn, cid, now_min)) and inf["alive"] and not inf["infant"]:
                witnesses.append(str(cid))
        for adj_id, is_rm, _lk in door_locks._room_exits(conn, room_id):
            for cid, rm in (sorted(locations.items()) if is_rm else ()):
                if rm == adj_id and cid not in member_cids and cid not in witnesses:
                    if (inf := _char_info(conn, cid, now_min)) and inf["alive"] and not inf["infant"] and _h01(f"{plot_id}|ear|{cid}|{int(now_min)}") < 0.35:
                        witnesses.append(str(cid))
    begun_did = plot_keep.begun_deed_id(plot_id)
    has_begun = deeds.get(conn, begun_did) is not None
    side_a = [str(cid) for cid, finfo in sorted(fighters.items()) if isinstance(finfo, dict) and finfo.get("side") == "a"]
    captured_a = [cid for cid in side_a if bool((fighters.get(cid) or {}).get("restrained") or (fighters.get(cid) or {}).get("yielded"))]
    plots.set_state(conn, plot_id, "succeeded" if target_dead else "exposed", now_min=int(now_min))
    _release_leader(conn, leader_id, now_min)
    if not target_dead and target_id and target_id not in witnesses and _is_alive(conn, target_id):
        witnesses.insert(0, target_id)
    for w_cid in witnesses:
        q_flag = w_cid != player_id
        for a_cid in side_a:
            if a_cid == leader_id and has_begun:
                deeds.learn(conn, w_cid, begun_did, "saw", int(now_min), queue=q_flag)
            elif deeds.get(conn, (cdid := f"deed_conspired_{plot_id}_{a_cid}")) is not None:
                deeds.learn(conn, w_cid, cdid, "saw", int(now_min), queue=q_flag)
        if captured_a and has_begun:
            deeds.learn(conn, w_cid, begun_did, "confessed", int(now_min), source=captured_a[0], queue=q_flag)

def check_night_ambush_on_sleep(conn, player_id: str, start_abs: int, end_abs: int, *, locations: dict | None = None) -> dict | None:
    from db import plot_keep
    pid = str(player_id or _resolve_player_id(conn))
    if not pid or not _is_alive(conn, pid):
        return None
    start_i, end_i = int(start_abs), int(end_abs)
    player_room = _resolve_target_room(conn, pid, "", locations, start_i)
    if not player_room:
        return None
    player_place = str(word.place_of(conn, player_room) or "")   # a lord abed at an inn or on the road is not in his keep
    candidates = [
        p for p in plots.plots_targeting(conn, pid, kind="kill", aim="blade", active_only=True)
        if p.get("state") == "ripe" and plot_keep.is_c2_plot(p)
        and (p.get("detail_obj") or {}).get("armed_night_ambush") and (not p.get("court_id") or str(p["court_id"]) == player_place)
    ]
    if not candidates:
        return None
    candidates.sort(key=lambda p: (-int(p.get("strength") or 0), str(p["id"])))
    plot = candidates[0]
    plot_id, fort_s = str(plot["id"]), str(plot.get("court_id") or player_place or "")
    detail_obj, members = dict(plot.get("detail_obj") or {}), plots.members_of(conn, plot_id)
    attackers = (_blade_attackers(conn, fort_s, str(plot["leader_id"]), members, locations, start_i)
                 if _is_alive(conn, str(plot.get("leader_id") or "")) else [])
    if not attackers:
        detail_obj["armed_night_ambush"] = False
        _save_detail(conn, plot_id, detail_obj, start_i)
        return None
    # The blades come in the NIGHT (22:00-05:00) and only while he sleeps through it: a nap
    # that never touches the dark has no ambush, and the door is tried at the ambush minute
    # (a bar that was not yet down when he lay down, or has been lifted by then, is read as it
    # stands then).
    win = next(((max(start_i, lo), min(end_i, hi))
                for d in range(start_i // 1440 - 1, end_i // 1440 + 1)
                for lo, hi in [(d * 1440 + 22 * 60, (d + 1) * 1440 + 5 * 60)]
                if max(start_i, lo) < min(end_i, hi) or (start_i == end_i and lo <= start_i <= hi)), None)
    if win is None:
        return None
    w_lo, w_hi = win
    span, h = w_hi - w_lo, zlib.crc32(f"{plot_id}|sleep|{start_i}".encode("utf-8"))
    ambush_abs = (w_lo + 60 + (h % (span - 120))) if span > 120 else ((w_lo + 1 + (h % (span - 1))) if span >= 2 else w_lo)
    ok, why = _can_breach_room(conn, plot_id, player_room, attackers, _member_cids(conn, members, ("leader", "recruit")),
                               locations, int(ambush_abs), fort_id=fort_s, jobs=_jobs_of(members))
    if not ok:
        detail_obj.update({"armed_night_ambush": False, "last_strike_try_day": _day_ord(conn, start_i)})
        _save_detail(conn, plot_id, detail_obj, start_i)
        return {"blocked": True, "plot_id": plot_id, "reason": why, "note": BLOCKED_DOOR_NOTE, "events": [BLOCKED_DOOR_NOTE]}
    return {"blocked": False, "plot_id": plot_id, "ambush_abs": int(ambush_abs), "room_id": player_room}

def trigger_night_ambush(conn, plot_id: str, ambush_abs: int, *, locations: dict | None = None,
                         player_id: str = "", events_out: list | None = None) -> dict:
    pid, plot = str(player_id or _resolve_player_id(conn)), plots.get_plot(conn, plot_id)
    if not plot or plot.get("state") != "ripe":
        return {"ok": False, "reason": "not_ripe", "plot_id": str(plot_id or "")}
    res = _launch_blade_ambush(conn, str(plot.get("court_id") or ""), plot, plots.members_of(conn, plot_id),
                               int(ambush_abs), locations=locations, player_id=pid, events_out=events_out, night_wake=True)
    if res.get("ok"):
        res["note"] = WAKE_AMBUSH_NOTE
    return res

def maybe_trigger_pastime_sleep_ambush(conn, pid: str, now_min: int, *, locations: dict | None = None) -> dict | None:
    now_i = int(now_min or 0)
    hour = (now_i % 1440) // 60
    player = str(pid or _resolve_player_id(conn)) if (hour >= 22 or hour < 5) else ""
    chk = check_night_ambush_on_sleep(conn, player, now_i, now_i + 60, locations=locations) if player else None
    if chk is None:
        return None
    if chk.get("blocked"):
        return {"blocked": True, "kind": "blocked", "plot_id": chk["plot_id"],
                "reason": chk.get("reason", ""), "note": BLOCKED_DOOR_NOTE, "events": [BLOCKED_DOOR_NOTE]}
    evs: list[str] = []
    trig = trigger_night_ambush(conn, chk["plot_id"], int(chk.get("ambush_abs") or now_i),
                                locations=locations, player_id=player, events_out=evs)
    return ({"ok": True, "blocked": False, "kind": "ambushed", "plot_id": chk["plot_id"],
             "fight_id": str(trig.get("fight_id") or ""), "state": trig.get("state"), "note": WAKE_AMBUSH_NOTE, "events": evs}
            if trig.get("ok") else None)

def _undermine_plots_for(conn, cid: str, aim: str, day_ord: int) -> list[dict]:
    """C2 undermine plots of `aim` that bind `cid` now: ripe ones, and struck ones whose window still runs."""
    out = []
    for p in plots.plots_of(conn, str(cid), active_only=False):
        d_obj = p.get("detail_obj") or {}
        if p.get("kind") != "undermine" or p.get("aim") != aim or not d_obj.get("c2_plot"):
            continue
        key = "bloc_until_day" if aim == "council" else "dues_active_until_day"
        if p.get("state") == "ripe" or (p.get("state") == "succeeded" and (d_obj.get("bloc_active") or aim == "dues")
                                        and day_ord <= int(d_obj.get(key) or 0)):
            out.append(p)
    return out

def council_plot_vote_side(conn, lord_pid: str, title_id: str, spec: dict | None, voter: str, seated=()) -> str | None:
    """How a member of a council undermine plot votes: against the lord it targets, against a rival officer it targets."""
    if not lord_pid or not voter or voter == lord_pid:
        return None
    day_ord, spec_d = _day_ord(conn, 0), dict(spec or {})
    m_kind, m_args = str(spec_d.get("kind") or ""), dict(spec_d.get("args") or {})
    fkey = str(spec_d.get("fiscal_key") or "").split(":", 1)[0]
    case = None
    if m_kind in ("press_case", "pardon_case") and m_args.get("case_id"):
        from db import justice_engine
        case = justice_engine.case_of(conn, m_args["case_id"])
    off_cid = officer_missions.seat_holder(conn, str(lord_pid), str(m_args.get("office") or "steward")) if m_kind == "dismiss_officer" else ""
    for p in _undermine_plots_for(conn, str(voter), "council", day_ord):
        tgt = str(p.get("target_id") or "")
        member_set = set(_member_cids(conn, plots.members_of(conn, str(p["id"])), ("leader", "recruit", "supporter"), alive_only=False))
        if str(voter) not in member_set:
            continue
        if m_kind == "dismiss_officer":
            if tgt == str(lord_pid):
                if off_cid and off_cid in member_set:
                    return "against"
                if off_cid:
                    op = _one(conn, "MATCH (a:Character {id: $a})-[r:OPINION_OF]->(b:Character {id: $b}) "
                                    "RETURN coalesce(r.score, 0) ORDER BY r.score DESC LIMIT 1", {"a": str(off_cid), "b": str(lord_pid)})
                    if op and int(op[0] or 0) >= 60:
                        return "for"
                return "against"
            if off_cid and off_cid == tgt:
                return "for"
        elif m_kind in ("press_case", "pardon_case"):
            accused, victim = str((case or {}).get("accused_id") or ""), str((case or {}).get("victim_id") or "")
            if tgt == str(lord_pid) and victim == str(lord_pid):
                return "for" if m_kind == "pardon_case" else "against"
            if tgt != str(lord_pid) and accused == tgt:
                return "for" if m_kind == "press_case" else "against"
        elif tgt == str(lord_pid):
            return "against"
        else:
            officer = {"marshal_ask": "marshal", "steward_ask": "steward"}.get(fkey)
            if officer and officer_missions.seat_holder(conn, str(lord_pid), officer) == tgt:
                return "against"
    return None

def withheld_dues_mult(conn, payer_cid: str, lord_cid: str, day_ord: int) -> float:
    if not payer_cid or not lord_cid or payer_cid == lord_cid:
        return 1.0
    day_i, best = int(day_ord), 1.0
    for p in plots.plots_targeting(conn, str(lord_cid), kind="undermine", aim="dues", active_only=False):
        d_obj = p.get("detail_obj") or {}
        if p.get("state") == "succeeded" and (d_obj.get("c2_plot") or d_obj.get("c4_plot")) and day_i <= int(d_obj.get("dues_active_until_day") or 0):
            for m in plots.members_of(conn, str(p["id"])):
                if str(m.get("cid") or "") == str(payer_cid):
                    if m.get("role") in ("leader", "recruit"):
                        return 0.0
                    if m.get("role") == "supporter":
                        best = min(best, 0.5)
    return float(best)

def sync_withheld_dues_state(conn, day_ord: int) -> None:
    """Sync active withhold-dues multipliers into fin_state['plot_withheld_dues'] outside any open txn."""
    day_i, raw_fs = int(day_ord), finance_engine._load_state(conn)
    fin_state, fresh = (raw_fs if isinstance(raw_fs, dict) else {}), {}
    for (pid,) in _rows(conn, "MATCH (p:PlotNode) WHERE p.kind = 'undermine' AND p.aim = 'dues' AND p.state = 'succeeded' RETURN p.id ORDER BY p.id ASC"):
        plot = plots.get_plot(conn, str(pid))
        d_obj = (plot or {}).get("detail_obj") or {}
        until_day, lord_cid = int(d_obj.get("dues_active_until_day") or 0), str((plot or {}).get("target_id") or "")
        if not plot or not lord_cid or not (d_obj.get("c2_plot") or d_obj.get("c4_plot")) or until_day < day_i:
            continue
        lord_tids = [str(r[0]) for r in _rows(conn, "MATCH (c:Character {id: $c})-[:HOLDS_TITLE]->(t:TitleNode) RETURN t.id ORDER BY t.id ASC", {"c": lord_cid}) if r[0]]
        top_lord_tid = str(lieges.top_title(conn, lord_cid) or (lord_tids[0] if lord_tids else ""))
        if not top_lord_tid:
            continue
        for m in plots.members_of(conn, str(pid)):
            role, mcid = str(m.get("role") or ""), str(m.get("cid") or "")
            if role not in ("leader", "recruit", "supporter") or not mcid or not _is_alive(conn, mcid):
                continue
            mult = 0.0 if role in ("leader", "recruit") else 0.5
            v_pairs = _rows(conn, "MATCH (c:Character {id: $c})-[:HOLDS_TITLE]->(vt:TitleNode)-[:DE_FACTO_VASSAL_OF]->(lt:TitleNode) WHERE lt.id IN $lts RETURN vt.id, lt.id ORDER BY vt.id ASC, lt.id ASC", {"c": mcid, "lts": lord_tids or [top_lord_tid]})
            targets = [(str(vt), str(lt)) for vt, lt in v_pairs if vt and lt]
            if not targets and (pt := lieges.top_title(conn, mcid)) and str(pt) != top_lord_tid:
                targets = [(str(pt), top_lord_tid)]
            for vt_id, lt_id in targets:
                key, bucket = f"title:{vt_id}", fresh.setdefault(lt_id, {})
                prev = bucket.get(key)
                if prev is None or mult < float(prev["mult"]) or (mult == float(prev["mult"]) and until_day > int(prev["until_day"])):
                    bucket[key] = {"mult": float(mult), "until_day": int(until_day)}
    fin_state["plot_withheld_dues"] = fresh
    finance_engine._save_state(conn, fin_state)

def note_withheld_aid(conn, payer_cid: str, lord_cid: str, shortfall_d: int, occasion: str, day_ord: int) -> None:
    """Record a withheld feudal aid/relief shortfall in fin_state (no new store)."""
    amt = int(shortfall_d or 0)
    if amt <= 0 or not payer_cid or not lord_cid:
        return
    raw_fs = finance_engine._load_state(conn)
    fin_state = raw_fs if isinstance(raw_fs, dict) else {}
    aids = list(fin_state.get("plot_withheld_aids") or []) + [{"payer_cid": str(payer_cid), "lord_cid": str(lord_cid), "shortfall_d": amt, "occasion": str(occasion or ""), "day_ord": int(day_ord)}]
    fin_state["plot_withheld_aids"] = aids[-64:]
    finance_engine._save_state(conn, fin_state)
    if (pid := _resolve_player_id(conn)) and str(lord_cid) == pid:
        _send_word_safe(conn, [f"{{t0}} withheld {amt}d owed upon {str(occasion or 'the levy').replace('_', ' ')}."],
                        [str(payer_cid)], kind="withheld_aid", bearer=officer_missions.seat_holder(conn, pid, "steward"))
