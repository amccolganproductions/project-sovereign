"""
fight_law.py — Guards and the law of a fight (Epic B, Phase B5).

WHAT THIS IS
------------
Every fight has a setting and witnesses. This module connects the fight engine
(`db/fight.py`) to the world's law, guards, deeds, wergild, and courts:

  * `onlookers`     classifies awake living souls in the room who are not in
                    the fight into `guards` (`outfit_store.is_martial` on roles)
                    and `watchers` (everyone else awake in the room).
  * `guards_join`   per-exchange guard intervention: guards watch a fists-only
                    brawl and never step in on fists; immediate intervention with
                    `aim="subdue"` when steel (`dl >= 1`) is drawn in a non-duel
                    fight, against the side that drew first (or FOR the guard's
                    own lord or his spouse/children at once, with no hesitation
                    roll, when the other side holds steel); never against the
                    guard's own lord or the lord's spouse/children; 0.25
                    hesitation roll per exchange before any guard raises a hand
                    against a living ruler/titled noble; never in a consented
                    duel unless terms are broken.
  * `record`        translates a finished fight's outcome into `deeds.record`,
                    `deeds.press`, `crime_actions.seize`, `justice_engine`
                    wergild + `OWES_DEBT`, and rivalry grudges.
  * `challenge`     a formal duel offer (`duel_first_blood`, `duel_yield`,
                    `duel_death`); refusal records `refused_challenge`.
  * `trial_by_combat` a peer's right at the shire court (or a knight's in hall)
                    when the accused is a living noble/knight: runs a `"trial"`
                    fight and settles the case through the court's own verdict
                    path (`acquitted` or `guilty`).
  * `brawl_joiners` awake tavern/hall onlookers (`Drunk`, `Wrathful`, or
                    `opinion >= 40` of a fighter, not a guard) who jump into a
                    brawl (`h01 < 0.35`).
  * `arm_wrestle`   zero-injury best-of-three tavern contest moving the wager
                    through `purse.transfer` (coin-conserving).
"""

import zlib

from db import arms
from db import outfit_store
from db import purse as coin


def h01(key):
    """Keyed uniform [0, 1): the same key, the same answer (the house pattern)."""
    return (zlib.crc32(key.encode()) % 100_000) / 100_000.0


def _d20(key):
    return 1 + int(h01(key) * 20)

LAWFUL_DUEL_KINDS = ("duel_first_blood", "duel_yield", "duel_death", "trial")
_GUARD_EXTRA_ROLES = ("sheriff", "bailiff", "constable", "watchman")
_CAPTAIN_WORDS = ("knight", "captain", "marshal")

# Session-level trial-by-combat demand flags (set by player chip or caller).
_TRIAL_DEMANDED: set[str] = set()
# Track duel wergilds already settled in-process so repeated record() calls on
# the same outcome stay coin-conserving and idempotent.
_WERGILD_PAID_KEYS: set[str] = set()


# ---------------------------------------------------------------------------
# Small DB helpers
# ---------------------------------------------------------------------------

def _rows(conn, query: str, params: dict | None = None) -> list:
    if conn is None:
        return []
    res = conn.execute(query, params or {})
    out = []
    while res.has_next():
        out.append(res.get_next())
    return out


def _one(conn, query: str, params: dict | None = None):
    r = _rows(conn, query, params)
    return r[0] if r else None


def _live_locations() -> dict:
    try:
        import tick_engine
        locs = tick_engine._get_locations()
        if isinstance(locs, dict):
            return locs
    except Exception:
        pass
    try:
        import move_engine
        locs = move_engine._get_locations()
        if isinstance(locs, dict):
            return locs
    except Exception:
        pass
    return {}


def _is_guard_roles(roles) -> bool:
    rlist = list(roles or [])
    if outfit_store.is_martial(rlist):
        return True
    low = " ".join(str(r or "") for r in rlist).lower()
    return any(w in low for w in _GUARD_EXTRA_ROLES)


def _is_captain_or_knight(roles) -> bool:
    low = " ".join(str(r or "") for r in (roles or [])).lower()
    return any(w in low for w in _CAPTAIN_WORDS)


def _room_souls(conn, room_id: str, locations: dict | None = None) -> list[str]:
    """Find every character id in `room_id`, combining the in-memory `locations`
    map (authoritative for castle souls tracked in it) with `LOCATED_IN` in the
    graph (so offline probes and uncached rooms work identically)."""
    if not room_id or conn is None:
        return []
    locs = _live_locations() if locations is None else locations
    try:
        from db import earshot as _ear_rs
        eye = _ear_rs.eye_room(room_id, locs)
    except Exception:
        eye = None
    if eye is not None:
        eye_locs, eye_rooms = eye
        return sorted(c for c, r in (eye_locs or {}).items()
                      if c and r in eye_rooms)
    here = set()
    if isinstance(locs, dict) and locs:
        for cid, rid in locs.items():
            if rid == room_id and cid:
                here.add(cid)
    for (cid,) in _rows(
        conn,
        "MATCH (c:Character)-[:LOCATED_IN]->(l:LocationNode {id: $r}) "
        "RETURN c.id ORDER BY c.id",
        {"r": room_id},
    ):
        if not cid:
            continue
        if isinstance(locs, dict) and cid in locs:
            if locs.get(cid) == room_id:
                here.add(cid)
        else:
            here.add(cid)
    return sorted(here)


def _unconscious_or_dying(conn, cid: str) -> bool:
    try:
        from db import conditions
        # No 'unconscious' / 'dying' condition exists: the gravest wound or
        # sickness (sev 4) is the soul laid low who neither watches nor joins.
        return conditions.worst_sev(conditions.conditions_of(conn, cid)) >= 4
    except Exception:
        return False


# ---------------------------------------------------------------------------
# 1. Onlookers (`onlookers`)
# ---------------------------------------------------------------------------

def onlookers(conn, room_id, exclude=(), *, locations=None, now_min=None) -> dict:
    """Classify every awake living soul in `room_id` who is not in `exclude`:
      - `guards`:   `outfit_store.is_martial` on roles (Guard, Watchman,
                    Sheriff, Bailiff, Knight, Captain, Man-at-Arms, Serjeant),
                    awake, in the room.
      - `watchers`: everyone else awake in the room.
    Returns `{"guards": [...], "watchers": [...]}`."""
    if not room_id or conn is None:
        return {"guards": [], "watchers": []}
    excl = {c for c in (exclude or ()) if c}
    here = [c for c in _room_souls(conn, room_id, locations) if c not in excl]
    if not here:
        return {"guards": [], "watchers": []}

    d_ord = (int(now_min) // 1440) if now_min is not None else 0
    info = {}
    for cid, roles, dead, gaoled in _rows(
        conn,
        "MATCH (c:Character) WHERE c.id IN $ids "
        "RETURN c.id, c.roles, coalesce(c.is_dead, false), "
        "coalesce(c.gaoled_until_day, 0) ORDER BY c.id",
        {"ids": list(here)},
    ):
        if dead:
            continue
        info[cid] = {
            "roles": list(roles or []),
            "gaoled": bool(d_ord and int(gaoled or 0) > d_ord),
        }

    candidates = [c for c in here if c in info and not _unconscious_or_dying(conn, c)]
    if not candidates:
        return {"guards": [], "watchers": []}

    # Check sleep using the schedule + body_truth oracle (challenge.py pattern).
    asleep_cids = set()
    if now_min is not None and int(now_min) > 0:
        players = [c for c in candidates if "Player" in info[c]["roles"]]
        try:
            from db import verb_law as _vl
            sched_asleep = {
                c for c in candidates
                if c not in players and _vl._asleep(conn, c, int(now_min))
            }
        except Exception:
            sched_asleep = set()
        if sched_asleep:
            try:
                from db import body_truth as _bt
                truths, _ = _bt.resolve_room(
                    conn,
                    room_id,
                    candidates,
                    int(now_min),
                    activity_of={c: "Asleep" for c in sched_asleep},
                    player_ids=players,
                    write=False,
                )
                for c in sched_asleep:
                    if (truths.get(c) or {}).get("posture") == "rest":
                        asleep_cids.add(c)
            except Exception:
                pass

    guards = []
    watchers = []
    for cid in candidates:
        if cid in asleep_cids:
            continue
        roles = info[cid]["roles"]
        if "Player" in roles:
            continue
        if not info[cid]["gaoled"] and _is_guard_roles(roles):
            guards.append(cid)
        else:
            watchers.append(cid)
    return {"guards": guards, "watchers": watchers}


# ---------------------------------------------------------------------------
# 2. Guard intervention (`guards_join`)
# ---------------------------------------------------------------------------

def _fort_of_room(conn, room_id: str) -> str:
    if not room_id or conn is None:
        return ""
    try:
        from db import location_chain    # the fort at or above (the one resolver)
        f = location_chain.fort_of_location(conn, room_id)
        if f:
            return f
    except Exception:
        pass
    # ...else this law's own reach: the Settlement or County above (not a fort -
    # the one resolver does not answer that, so the climb stays here)
    cur = room_id
    for _ in range(6):
        row = _one(
            conn,
            "MATCH (p:LocationNode)-[:CONTAINS]->(l:LocationNode {id: $id}) "
            "RETURN p.id, p.type ORDER BY p.id LIMIT 1",
            {"id": cur},
        )
        if not row:
            break
        if row[1] in ("Fortification", "Settlement", "County"):
            return row[0] or ""
        cur = row[0]
    return ""


def _lord_and_family_of(conn, room_id: str, guard_cid: str) -> set[str]:
    """Return the set of cids a guard in `room_id` will NEVER raise a hand
    against: the fort's ruler, the guard's own employing/council lord, and
    their spouses and children."""
    lords = set()
    fort_id = _fort_of_room(conn, room_id)
    if fort_id or room_id:
        try:
            from db import justice_engine as je
            if fort_id:
                l_cid, _t, _p = je._soke_lord(conn, fort_id)
                if l_cid:
                    lords.add(l_cid)
            county = je.county_of(conn, fort_id, room_id=room_id or "")
            if county:
                c_lord, _ct, _cp, _cl = je._county_lord(conn, county)
                if c_lord:
                    lords.add(c_lord)
        except Exception:
            pass
    if guard_cid:
        row = _one(
            conn,
            "MATCH (c:Character {id: $id}) "
            "RETURN coalesce(c.serves_cid, ''), coalesce(c.council_of, '')",
            {"id": guard_cid},
        )
        if row:
            if row[0]:
                lords.add(row[0])
            if row[1]:
                lords.add(row[1])
    protected = set(lords)
    for lid in list(lords):
        for (kin_cid,) in _rows(
            conn,
            "MATCH (x:Character {id: $id})-"
            "[:IS_PARENT_OF|IS_CHILD_OF|MARRIED_TO]-(y:Character) "
            "RETURN DISTINCT y.id ORDER BY y.id",
            {"id": lid},
        ):
            if kin_cid:
                protected.add(kin_cid)
    return protected


def _is_ruler(conn, cid: str) -> bool:
    """True when `cid` is a living title holder (`HOLDS_TITLE`)."""
    if not cid or conn is None:
        return False
    row = _one(
        conn,
        "MATCH (c:Character {id: $id})-[:HOLDS_TITLE]->(t:TitleNode) "
        "WHERE coalesce(c.is_dead, false) = false "
        "RETURN t.id ORDER BY t.id LIMIT 1",
        {"id": cid},
    )
    return bool(row)


def _weapon_dl(weapon_key: str) -> int:
    w = arms.WEAPONS.get(weapon_key or "fists") or arms.WEAPONS["fists"]
    return int(w.get("dl", 0))


def _is_steel_weapon(weapon_key: str) -> bool:
    """True when `weapon_key` is drawn steel (`dl >= 1` excluding `'bite'`)."""
    wk = str(weapon_key or "fists").strip().lower()
    return wk != "bite" and _weapon_dl(wk) >= 1


def guards_join(conn, fight, now_min, *, locations=None) -> list[tuple[str, str, str]]:
    """Per-exchange guard check called at Step 0 of `fight._run_exchange`.
    Returns `[(guard_cid, side, aim), ...]`."""
    if not isinstance(fight, dict) or fight.get("ended") or conn is None:
        return []
    room_id = fight.get("room_id") or ""
    if not room_id:
        return []
    fighters = fight.get("fighters") or {}
    side_a = list(fight.get("a") or [])
    side_b = list(fight.get("b") or [])
    in_fight = set(side_a) | set(side_b) | set(fighters.keys())

    onl = onlookers(conn, room_id, exclude=in_fight, locations=locations, now_min=now_min)
    cand_guards = onl.get("guards") or []
    if not cand_guards:
        return []

    kind = fight.get("kind") or "brawl"
    exch = int(fight.get("exchange") or 1)
    fight_id = str(fight.get("fight_id") or "fight")

    # Detect who drew steel first (`dl >= 1`, excluding natural "bite").
    drew_first = fight.get("drew_first") or ""
    if drew_first and not _is_steel_weapon((fighters.get(drew_first) or {}).get("weapon") or "fists"):
        drew_first = ""
    if not drew_first:
        for cid in side_a + side_b:
            f = fighters.get(cid) or {}
            if _is_steel_weapon(f.get("weapon") or "fists"):
                drew_first = cid
                fight["drew_first"] = cid
                break
    any_steel = bool(drew_first) or any(
        _is_steel_weapon((f or {}).get("weapon") or "fists")
        for f in fighters.values()
    )

    target_cid = ""
    target_side = ""

    if kind in LAWFUL_DUEL_KINDS or (fight.get("meta") or {}).get("tourney_id"):
        # In a consented duel, guards never join unless a fighter breaks the
        # terms (strikes a yielded foe).
        breaker = next(
            (cid for cid, f in fighters.items() if (f or {}).get("struck_yielding")),
            "",
        )
        if not breaker:
            return []
        target_cid = breaker
        target_side = (fighters.get(breaker) or {}).get("side") or "a"
    elif not any_steel:
        # Fists only: guards are interested onlookers and never step in (user
        # 10-28: they watch a fist fight or brawl; they intervene only in steel).
        return []
    else:
        # Steel fight (or weapon drawn in a non-duel fight): join against the
        # side that drew first.
        if drew_first and drew_first in fighters:
            target_cid = drew_first
            target_side = (fighters.get(drew_first) or {}).get("side") or "a"
        else:
            target_side = "a"
            target_cid = side_a[0] if side_a else ""

    default_join_side = "b" if target_side == "a" else "a"
    default_opposing = [
        cid for cid, f in fighters.items()
        if (f or {}).get("side") == target_side
    ]
    if target_cid and target_cid not in default_opposing:
        default_opposing.insert(0, target_cid)

    side_a_all = list(dict.fromkeys(side_a + [cid for cid, f in fighters.items() if (f or {}).get("side") == "a"]))
    side_b_all = list(dict.fromkeys(side_b + [cid for cid, f in fighters.items() if (f or {}).get("side") == "b"]))
    a_has_steel = any(_is_steel_weapon((fighters.get(c) or {}).get("weapon") or "fists") for c in side_a_all)
    b_has_steel = any(_is_steel_weapon((fighters.get(c) or {}).get("weapon") or "fists") for c in side_b_all)

    joined: list[tuple[str, str, str]] = []
    for g_cid in cand_guards:
        protected = _lord_and_family_of(conn, room_id, g_cid)
        a_has_lord = any(c in protected for c in side_a_all)
        b_has_lord = any(c in protected for c in side_b_all)

        # When one side holds the guard's own lord (or the lord's spouse/children)
        # and the other side holds steel, the guard joins FOR his lord at once,
        # with NO ruler hesitation roll.
        if kind not in LAWFUL_DUEL_KINDS:
            if a_has_lord and not b_has_lord and b_has_steel:
                aim = "subdue"
                joined.append((g_cid, "a", aim))
                print(f"[law] guard {g_cid} joins {fight_id} FOR own lord on side a (aim={aim})")
                continue
            if b_has_lord and not a_has_lord and a_has_steel:
                aim = "subdue"
                joined.append((g_cid, "b", aim))
                print(f"[law] guard {g_cid} joins {fight_id} FOR own lord on side b (aim={aim})")
                continue

        join_side = default_join_side
        opposing_cids = default_opposing

        # A guard never acts against his own lord or the lord's spouse/children.
        if any(c in protected for c in opposing_cids):
            print(f"[law] guard {g_cid} refuses to act against own lord/kin in {fight_id}")
            continue

        # Hesitation before any living ruler (title holder).
        if any(_is_ruler(conn, c) for c in opposing_cids):
            thresh = 0.25  # spec B5: every guard, captain or not
            roll = h01(f"guard|{g_cid}|{fight_id}|{exch}")
            if roll >= thresh:
                print(
                    f"[law] guard {g_cid} hesitates before ruler in {fight_id} "
                    f"(roll={roll:.2f} >= {thresh:.2f})"
                )
                continue

        # Guards always "subdue" (spec B5): the flat of the blade, then the law
        # (a restrained aggressor is seized in record()).
        aim = "subdue"
        joined.append((g_cid, join_side, aim))
        print(f"[law] guard {g_cid} joins {fight_id} on side {join_side} (aim={aim})")

    return joined


def _is_guard_cid(conn, cid: str) -> bool:
    if not cid or conn is None:
        return False
    row = _one(conn, "MATCH (c:Character {id: $id}) RETURN c.roles", {"id": cid})
    if not row:
        return False
    roles = list(row[0] or [])
    return "Player" not in roles and _is_guard_roles(roles)


# ---------------------------------------------------------------------------
# 2b. Answering a Shout for Help (`answer_shout`)
# ---------------------------------------------------------------------------

def _outdoor_listeners(conn, room_id: str, shouter_cid: str, exclude: set[str], locs: dict, now_min: int) -> list:
    import math
    try:
        from db import earshot as _ear
        scene = _ear.scene_of(conn, room_id)
    except Exception:
        return []
    if not scene:
        return []
    cands = ((set(_ear.on_scene_ids(conn, scene, locs)) if locs else set()) or set(_room_souls(conn, room_id, locs))) - exclude
    spots = _ear.fresh_spots(scene, int(now_min)) or {}
    s_pt = spots.get(shouter_cid) or _ear.last_spot(scene, shouter_cid)
    cands = {c for c in cands if c in spots and math.hypot(spots[c][0] - s_pt[0], spots[c][1] - s_pt[1]) <= 100.0} if s_pt else set(sorted(cands)[:6])
    d_ord = (int(now_min) // 1440) if now_min else 0
    return [] if not cands else [
        (cid, locs.get(cid) or room_id, _is_guard_roles(list(roles or [])))
        for cid, roles, dead, gaoled in _rows(
            conn, "MATCH (c:Character) WHERE c.id IN $ids RETURN c.id, c.roles, coalesce(c.is_dead, false), coalesce(c.gaoled_until_day, 0) ORDER BY c.id",
            {"ids": sorted(cands)})
        if not dead and "Player" not in (roles or []) and not (d_ord and int(gaoled or 0) > d_ord) and not _unconscious_or_dying(conn, cid)
    ]


def _is_bonded(conn, a: str, b: str) -> bool:
    for q in (
        "MATCH (a:Character {id:$a})-[:IS_PARENT_OF|IS_CHILD_OF|MARRIED_TO|IS_LOVER|IS_FRIEND]-(b:Character {id:$b}) RETURN count(b)",
        "MATCH (a:Character {id:$a})<-[:IS_PARENT_OF]-(:Character)-[:IS_PARENT_OF]->(b:Character {id:$b}) RETURN count(b)",
        "MATCH (a:Character {id:$a})-[:CONCUBINE_OF]-(b:Character {id:$b}) RETURN count(b)",
    ):
        try:
            r = _one(conn, q, {"a": a, "b": b})
            if r and int(r[0] or 0) > 0:
                return True
        except Exception:
            pass
    return False


def answer_shout(conn, fight: dict, shouter, now_min: int, locations=None) -> dict:
    """Resolve symmetric `shout` for help; queues unbarred joiners into `pending_joiners` and barred responders into `door_batterers`."""
    empty = {"heard": 0, "joining": [], "battering": [], "hue": [], "ignored": [], "text": ""}
    room_id = (fight.get("room_id") or "") if isinstance(fight, dict) else ""
    if not room_id or fight.get("ended") or conn is None:
        return empty
    shouter_cid = shouter.get("cid", "") if isinstance(shouter, dict) else str(shouter or "")
    fighters = fight.get("fighters") or {}
    shouter_side = (shouter.get("side") if isinstance(shouter, dict) else (fighters.get(shouter_cid) or {}).get("side")) or ("a" if shouter_cid in (fight.get("a") or []) else "b")
    foe_cids = [c for c, f in fighters.items() if (f or {}).get("side") != shouter_side]
    locs, now_i, exch, fight_id = (_live_locations() if locations is None else locations), int(now_min or 0), int(fight.get("exchange") or 1), str(fight.get("fight_id") or "fight")

    seen = set(fighters) | set(fight.get("a") or []) | set(fight.get("b") or []) | {
        x["cid"] for k in ("door_batterers", "pending_joiners") for x in (fight.get(k) or []) if isinstance(x, dict) and x.get("cid")}
    cands, rooms_scan = [], [room_id]
    try:
        from db import sneak_state as _ss
        rooms_scan.extend(a for a in _ss._adjacent_rooms(conn, room_id) if a and a != room_id)
    except Exception:
        pass
    for rid in rooms_scan:
        onl = onlookers(conn, rid, exclude=seen, locations=locs, now_min=now_i)
        for is_g, grp in ((True, onl.get("guards") or []), (False, onl.get("watchers") or [])):
            for c in grp:
                seen.add(c)
                cands.append((c, rid, is_g, False))
    for cid, froom, is_g in _outdoor_listeners(conn, room_id, shouter_cid, seen, locs or {}, now_i):
        seen.add(cid)
        cands.append((cid, froom, is_g, True))
    if not cands:
        return {**empty, "text": "The cry echoes into silence — no one is near enough to hear."}

    from db import door_locks as _dl
    is_ambush = bool((fight.get("meta") or {}).get("ambush_escalation") or (fight.get("meta") or {}).get("bite_escalation"))
    cands.sort(key=lambda x: (0 if x[2] else 1, 0 if x[1] == room_id else 1, x[0]))
    joining, battering, hue_list, ignored = [], [], [], []
    for cid, from_room, is_guard, is_out in cands:
        nrow = _one(conn, "MATCH (c:Character {id:$id}) RETURN c.name", {"id": cid})
        name = nrow[0] if (nrow and nrow[0]) else cid
        traits, _ = _char_traits_and_martial(conn, cid)
        barred = not is_out and from_room != room_id and _dl.is_door_barred(conn, from_room, room_id, now_i)
        op_row = _one(conn, "MATCH (a:Character {id:$a})-[e:OPINION_OF]->(b:Character {id:$b}) RETURN e.score", {"a": cid, "b": shouter_cid}) if shouter_cid else None
        op = int(op_row[0] or 0) if op_row else 0
        if "Craven" in traits and not is_guard:
            dec = "hue"
        elif is_guard or (shouter_cid and _is_bonded(conn, cid, shouter_cid)) or op >= 30 or bool({"Brave", "Compassionate", "Just"} & traits):
            prot = _lord_and_family_of(conn, room_id, cid) if (is_guard and not barred and not is_ambush) else set()
            dec = "ignore" if (prot and shouter_cid not in prot and foe_cids and all(c in prot for c in foe_cids)) else "join"
        elif bool({"Callous", "Cynical", "Sadistic", "Lazy"} & traits) or op <= -35:
            dec = "ignore"
        else:
            r = h01(f"shout|{cid}|{fight_id}|{exch}")
            dec = "join" if r < 0.45 else ("hue" if r < 0.70 else "ignore")
        if dec == "join" and len(joining) + len(battering) < 3:
            rec = {"cid": cid, "name": name, "side": shouter_side, "from_room": from_room, "guard": bool(is_guard), "aim": "subdue" if is_guard else "defend"}
            if barred:
                rec["progress"] = 0
                fight.setdefault("door_batterers", []).append(rec)
                battering.append(rec)
            else:
                if from_room != room_id and isinstance(locs, dict):
                    locs[cid] = room_id
                try:
                    import move_engine
                    if from_room != room_id:
                        move_engine.set_npc_live(cid, room_id)
                except Exception:
                    pass
                fight.setdefault("pending_joiners", []).append(rec)
                joining.append(rec)
        elif dec == "hue":
            try:
                _is_masked_sh = bool((fight.get("meta") or {}).get("masked"))
                if foe_cids and from_room == room_id and not _is_masked_sh:
                    from db import crime_actions as _ca
                    from db import sneak_state as _sn_sh
                    if _sn_sh.witness_identifies(
                        conn, cid, foe_cids[0], room_id=room_id, now_min=now_i
                    ):
                        _ca.raise_hue(
                            conn, foe_cids[0], _fort_of_room(conn, room_id),
                            "", cid, now_i,
                        )
            except Exception:
                pass
            hue_list.append({"cid": cid, "name": name, "from_room": from_room})
        else:
            ignored.append(cid)
    parts = [s for s in (
        f"{', '.join(x['name'] for x in joining)} {'hears' if len(joining) == 1 else 'hear'} the cry and {'rushes' if len(joining) == 1 else 'rush'} to help!" if joining else "",
        f"Footsteps thunder outside — {', '.join(x['name'] for x in battering)} {'throws' if len(battering) == 1 else 'throw'} their weight toward the barred door!" if battering else "",
        f"{', '.join(x['name'] for x in hue_list)} {'flees' if len(hue_list) == 1 else 'flee'} to raise the watch!" if (hue_list and not joining and not battering) else "",
    ) if s]
    return {"heard": len(cands), "joining": joining, "battering": battering, "hue": hue_list,
            "ignored": ignored, "text": " ".join(parts) if parts else "The cry echoes out, but no one comes."}


# ---------------------------------------------------------------------------
# 3. Recording deeds, wergild, grudges & seizing (`record`)
# ---------------------------------------------------------------------------

def _is_dead(conn, cid: str) -> bool:
    if not cid or conn is None:
        return True
    row = _one(
        conn,
        "MATCH (c:Character {id: $id}) RETURN coalesce(c.is_dead, false)",
        {"id": cid},
    )
    return bool(row[0]) if row else True


def _is_officer_or_lord(conn, cid: str) -> bool:
    if not cid or conn is None:
        return False
    if _is_ruler(conn, cid) or _is_guard_cid(conn, cid):
        return True
    row = _one(
        conn,
        "MATCH (c:Character {id: $id}) "
        "RETURN coalesce(c.is_noble, false), coalesce(c.council_of, ''), "
        "coalesce(c.justice_of, '')",
        {"id": cid},
    )
    if not row:
        return False
    return bool(row[0] or row[1] or row[2])


def _set_grudge(conn, victim_cid: str, actor_cid: str) -> None:
    """Give `victim_cid` a rivalry grudge against `actor_cid` (reusing the
    pattern of `deeds.record_assault`)."""
    if not victim_cid or not actor_cid or victim_cid == actor_cid or conn is None:
        return
    try:
        from db import drama_engine as de
        de._bump_edge(conn, victim_cid, actor_cid, "OPINION_OF", -25)
    except Exception as exc:
        print(f"[law] grudge {victim_cid} -> {actor_cid} skipped: {exc}")


def _pay_duel_wergild(
    conn,
    slayer_cid: str,
    victim_cid: str,
    fight_id: str,
    d_ord: int,
    *,
    eldest_kin: str = "",
) -> dict:
    """Pay lawful duel wergild from `slayer_cid` to `victim_cid`'s eldest living
    kin using `justice_engine`'s own helpers (`_gold_of`, `_add_gold`, `_owe`,
    `jm.wergild_of`). Coin-conserving: every penny subtracted from `slayer_cid`
    is added to `kin_cid`, and any shortfall stands as `OWES_DEBT`."""
    if not slayer_cid or not victim_cid or slayer_cid == victim_cid or conn is None:
        return {"paid": 0, "owed": 0, "kin": None}
    wkey = f"duel_wergild|{fight_id}|{slayer_cid}|{victim_cid}"
    if wkey in _WERGILD_PAID_KEYS:
        return {"paid": 0, "owed": 0, "kin": None}

    from db import justice_engine as je
    from db import justice_model as jm

    kin = eldest_kin if (eldest_kin and not _is_dead(conn, eldest_kin)) else None
    if not kin:
        kin = je.eldest_kin(conn, victim_cid)
    if not kin:
        w_row = _one(
            conn,
            "MATCH (x:Character {id: $c})-[:WIDOW_OF]-(y:Character) "
            "WHERE coalesce(y.is_dead, false) = false "
            "RETURN y.id, y.dob ORDER BY y.dob, y.id LIMIT 1",
            {"c": victim_cid},
        )
        if w_row and w_row[0]:
            kin = str(w_row[0])
    if kin == slayer_cid:
        # A kinslayer owes the blood-price to himself: nothing moves.
        kin = None

    amount = int(jm.wergild_of("commoner", is_noble=je._is_noble(conn, victim_cid)))
    if not kin:
        _WERGILD_PAID_KEYS.add(wkey)
        print(f"[law] duel wergild for {victim_cid}: no living kin found (amount={amount}d)")
        return {"paid": 0, "owed": 0, "kin": None}

    have = max(0, int(je._gold_of(conn, slayer_cid) or 0))
    paid = min(have, amount)
    owed = amount - paid
    if paid > 0:
        je._add_gold(conn, slayer_cid, -paid)
        je._add_gold(conn, kin, paid)
    if owed > 0:
        je._owe(
            conn,
            slayer_cid,
            kin,
            owed,
            f"duel_wergild_{fight_id}_{victim_cid}",
            "wergild",
            max(1, int(d_ord)),
        )
    _WERGILD_PAID_KEYS.add(wkey)
    print(
        f"[law] duel wergild {slayer_cid} -> {kin} (for {victim_cid}): "
        f"paid={paid}d owed={owed}d"
    )
    return {"paid": paid, "owed": owed, "kin": kin}


def _press_and_maybe_seize(
    conn,
    guard_cid: str,
    culprit_cid: str,
    deed_id: str,
    room_id: str,
    now_min: int,
    events_out,
    *,
    do_seize: bool = False,
    culprit_fled: bool = False,
    culprit_dead: bool = False,
    locations=None,
) -> str | None:
    """Have `guard_cid` press `deed_id` (`deeds.press`) and, when `do_seize` is
    True, march `culprit_cid` to the cells via `crime_actions.seize`."""
    if not guard_cid or not deed_id or not culprit_cid or conn is None:
        return None
    if _is_dead(conn, guard_cid) or _unconscious_or_dying(conn, guard_cid):
        return None
    if room_id and guard_cid not in _room_souls(conn, room_id, locations):
        return None
    if culprit_fled or culprit_dead or _is_dead(conn, culprit_cid):
        return None
    if culprit_cid in _lord_and_family_of(conn, room_id, guard_cid):
        print(f"[law] guard {guard_cid} refuses to press/seize own lord/kin {culprit_cid}")
        return None
    try:
        from db import deeds
        from db import justice_engine as je
        deeds.learn(conn, guard_cid, deed_id, "saw", int(now_min), queue=False)
        existing_row = _one(
            conn,
            "MATCH (k:CaseNode) WHERE k.deed_id = $d "
            "AND k.state IN ['reported', 'accused', 'grievance', 'bound_over'] "
            "RETURN k.id, coalesce(k.accused_id, ''), coalesce(k.state, '') "
            "ORDER BY k.id LIMIT 1",
            {"d": deed_id},
        )
        if existing_row and existing_row[0]:
            ex_id, ex_acc, ex_st = str(existing_row[0]), str(existing_row[1]), str(existing_row[2])
            if not ex_acc or ex_st == "reported":
                conn.execute(
                    "MATCH (k:CaseNode {id: $id}) "
                    "SET k.accused_id = $a, "
                    "k.accuser_id = CASE WHEN coalesce(k.accuser_id, '') = '' THEN $g ELSE k.accuser_id END, "
                    "k.state = CASE WHEN k.state = 'reported' THEN 'accused' ELSE k.state END",
                    {"id": ex_id, "a": culprit_cid, "g": guard_cid},
                )
        case_id = deeds.press(conn, guard_cid, deed_id, minute=int(now_min))
    except Exception as exc:
        print(f"[law] guard press failed on {deed_id}: {exc}")
        return None
    if not case_id or not do_seize:
        return case_id
    try:
        from db import crime_actions as ca
        kase = je.case_of(conn, case_id) or {}
        ev_id = kase.get("event_id") or (
            case_id[5:] if str(case_id).startswith("case_") else str(case_id)
        )
        fort_id = kase.get("fort_id") or _fort_of_room(conn, room_id)
        evs = events_out if isinstance(events_out, list) else []
        ca.seize(
            conn,
            culprit_cid,
            fort_id,
            ev_id,
            int(now_min),
            evs,
            locations=locations,
            guard_cid=guard_cid,
        )
        print(f"[law] guard {guard_cid} seized {culprit_cid} on case {case_id}")
    except Exception as exc:
        print(f"[law] guard seize failed on {culprit_cid}: {exc}")
    return case_id


def _sync_death_deed(
    conn,
    did: str,
    kind: str,
    slayer_cid: str,
    victim_cid: str,
    room_id: str,
    crime_key: str,
) -> None:
    """Ensure an existing `deeds.death_id(victim_cid)` node carries the fight's
    `kind`, `actor_id`, `crime_key`, and `(slayer)-[:DID]->(deed)` edge."""
    if not did or not slayer_cid or conn is None:
        return
    try:
        from db import deeds
        # Only the Deed's real columns (deeds.py's CREATE NODE TABLE Deed); the
        # doer is an INVOLVED_IN role='actor' edge, never a column.
        conn.execute(
            "MATCH (d:Deed {id: $d}) "
            "SET d.kind = $k, d.victim_id = $v, d.crime_key = $cr",
            {"d": did, "k": kind, "v": victim_cid or "", "cr": crime_key or ""},
        )
        deeds._involve(conn, slayer_cid, did, "actor")
        if victim_cid:
            deeds._involve(conn, victim_cid, did, "victim")
        deeds.learn(conn, slayer_cid, did, "did", 0, queue=False)
    except Exception as exc:
        print(f"[law] sync death deed {did} skipped: {exc}")


def record(conn, outcome, now_min, events_out=None, *, locations=None) -> list[str]:
    """Translate a finished fight's `outcome` dict into deeds, wergild,
    grudges, and guard presses/seizures. Returns `deed_ids`."""
    if not isinstance(outcome, dict) or conn is None:
        return []

    from db import deeds

    kind = outcome.get("kind") or "brawl"
    room_id = outcome.get("room_id") or ""
    fight_id = str(outcome.get("fight_id") or f"fight_{int(now_min)}")
    ended_by = outcome.get("ended_by") or ""
    winner_side = outcome.get("winner_side") or ""
    fighters = outcome.get("fighters") or {}
    now_i = int(now_min or 0)
    d_ord = max(1, now_i // 1440)

    side_a = [c for c, f in fighters.items() if (f or {}).get("side") == "a"]
    side_b = [c for c, f in fighters.items() if (f or {}).get("side") == "b"]

    onl = (
        onlookers(conn, room_id, exclude=set(fighters.keys()), locations=locations, now_min=now_i)
        if room_id
        else {"guards": [], "watchers": []}
    )
    room_souls_now = set(_room_souls(conn, room_id, locations)) if room_id else set()
    guards_in_fight = [
        c for c, f in fighters.items()
        if _is_guard_cid(conn, c)
        and isinstance(f, dict)
        and not f.get("dead")
        and not f.get("fled")
        and not f.get("out")
        and not f.get("yielded")
        and int(f.get("sev_taken") or 0) < 4
        and not _is_dead(conn, c)
        and not _unconscious_or_dying(conn, c)
        and (not room_id or c in room_souls_now)
    ]
    guards_present = list(dict.fromkeys(guards_in_fight + (onl.get("guards") or [])))
    all_room_souls = list(
        dict.fromkeys(list(fighters.keys()) + (onl.get("guards") or []) + (onl.get("watchers") or []))
    )

    meta = outcome.get("meta") or {}
    is_masked = bool(meta.get("masked"))
    is_bite_esc = bool(meta.get("bite_escalation") or meta.get("crime_kind") == "bite")

    def _wit_for(*exclude_cids: str) -> list[str]:
        ex = {c for c in exclude_cids if c}
        return [c for c in all_room_souls if c not in ex and not _is_dead(conn, c)]

    def _wit_split(actor_cid: str, *exclude_cids: str) -> tuple[list[str], list[str]]:
        wits = _wit_for(*exclude_cids)
        if not wits:
            return [], []
        if is_masked:
            return [], wits
        id_w, unk_w = [], []
        try:
            from db import crime_actions as _ca_fl
            _obs_fn = _ca_fl._obscured_by_light_or_hood
        except Exception:
            _obs_fn = None
        for w in wits:
            if _obs_fn and room_id and _obs_fn(conn, w, actor_cid, room_id, now_i):
                unk_w.append(w)
            else:
                id_w.append(w)
        return id_w, unk_w

    def _teach_unknown(did: str | None, unk_wits: list[str]) -> None:
        if not did or not unk_wits:
            return
        for w in unk_wits:
            try:
                deeds.learn(conn, w, did, "saw_unknown", now_i)
            except Exception:
                pass

    deed_ids: list[str] = []

    def _add_deed(did: str | None) -> None:
        if did and did not in deed_ids:
            deed_ids.append(did)

    # Identify aggressor / culprit and primary opponent.
    drew_first = outcome.get("drew_first") or ""
    if drew_first and drew_first in fighters:
        culprit = drew_first
        culprit_side = (fighters.get(culprit) or {}).get("side") or "a"
    else:
        culprit = side_a[0] if side_a else (next(iter(fighters), ""))
        culprit_side = (fighters.get(culprit) or {}).get("side") or "a"
    other_side = [c for c, f in fighters.items() if (f or {}).get("side") != culprit_side]
    primary_victim = other_side[0] if other_side else ""

    dead_cids = [c for c, f in fighters.items() if (f or {}).get("dead")]

    # 1. `struck_yielding` and `spared_foe` (and `looted_dead` if present).
    for cid, f in fighters.items():
        if not isinstance(f, dict):
            continue
        f_side = f.get("side") or "a"
        foes = [c for c, of in fighters.items() if (of or {}).get("side") != f_side]
        foe = foes[0] if foes else primary_victim
        if f.get("struck_yielding") and foe:
            id_w, unk_w = _wit_split(cid, cid, foe)
            did = deeds.record(
                conn,
                "struck_yielding",
                cid,
                victim_id=foe,
                place_id=room_id,
                minute=now_i,
                witnesses=id_w,
            )
            _teach_unknown(did, unk_w)
            _add_deed(did)
            if not is_masked:
                _set_grudge(conn, foe, cid)
            print(f"[law] recorded struck_yielding by {cid} on {foe} -> {did}")
        if f.get("spared"):
            # `cid` was spared by the winning opponent.
            victor = next(
                (
                    c for c in foes
                    if not (fighters.get(c) or {}).get("dead")
                    and not (fighters.get(c) or {}).get("out")
                ),
                foes[0] if foes else "",
            )
            if victor:
                did = deeds.record(
                    conn,
                    "spared_foe",
                    victor,
                    victim_id=cid,
                    place_id=room_id,
                    minute=now_i,
                    witnesses=_wit_for(victor, cid),
                )
                _add_deed(did)
                try:
                    from db import drama_engine as de
                    de._bump_edge(conn, cid, victor, "OPINION_OF", 10)
                except Exception:
                    pass
                print(f"[law] recorded spared_foe by {victor} for {cid} -> {did}")

    for item in outcome.get("looted_dead") or ():
        if isinstance(item, (list, tuple)) and len(item) >= 2:
            looter, corpse = item[0], item[1]
            did = deeds.record(
                conn,
                "looted_dead",
                looter,
                victim_id=corpse,
                place_id=room_id,
                minute=now_i,
                witnesses=_wit_for(looter, corpse),
            )
            _add_deed(did)
            print(f"[law] recorded looted_dead by {looter} on {corpse} -> {did}")

    if meta.get("tourney_id"):
        if not any(isinstance(f, dict) and f.get("struck_yielding") for f in fighters.values()) and not (meta.get("plot_id") and meta.get("plot_exposed")):
            return deed_ids
    # 2. Consented duels (`duel_first_blood`, `duel_yield`, `duel_death`, `trial`).
    if kind in LAWFUL_DUEL_KINDS:
        if dead_cids:
            for victim_cid in dead_cids:
                v_side = (fighters.get(victim_cid) or {}).get("side") or "b"
                slayers = [
                    c for c, f in fighters.items()
                    if (f or {}).get("side") != v_side and not (f or {}).get("dead")
                ]
                if not slayers:
                    slayers = [c for c, f in fighters.items() if (f or {}).get("side") != v_side]
                slayer_cid = slayers[0] if slayers else culprit
                slayer_f = fighters.get(slayer_cid) or {}
                victim_f = fighters.get(victim_cid) or {}
                death_did = deeds.death_id(victim_cid)
                if slayer_f.get("struck_yielding") or (meta.get("tourney_id") and meta.get("plot_id") and meta.get("plot_exposed")):
                    # Broke the duel terms by killing a yielded foe -> murder.
                    did = deeds.record(
                        conn,
                        "murder",
                        slayer_cid,
                        victim_id=victim_cid,
                        place_id=room_id,
                        minute=now_i,
                        crime_key="murder",
                        witnesses=_wit_for(slayer_cid, victim_cid),
                        deed_id=death_did,
                    )
                    _sync_death_deed(conn, did, "murder", slayer_cid, victim_cid, room_id, "murder")
                    _add_deed(did)
                    if guards_present and did:
                        _press_and_maybe_seize(
                            conn,
                            guards_present[0],
                            slayer_cid,
                            did,
                            room_id,
                            now_i,
                            events_out,
                            do_seize=True,
                            culprit_fled=bool(slayer_f.get("fled")),
                            culprit_dead=bool(slayer_f.get("dead")),
                            locations=locations,
                        )
                else:
                    did = deeds.record(
                        conn,
                        "duel_slaying",
                        slayer_cid,
                        victim_id=victim_cid,
                        place_id=room_id,
                        minute=now_i,
                        crime_key="",
                        witnesses=_wit_for(slayer_cid, victim_cid),
                        deed_id=death_did,
                    )
                    _sync_death_deed(conn, did, "duel_slaying", slayer_cid, victim_cid, room_id, "")
                    _add_deed(did)
                    _pay_duel_wergild(
                        conn,
                        slayer_cid,
                        victim_cid,
                        fight_id,
                        d_ord,
                        eldest_kin=str(victim_f.get("eldest_kin") or ""),
                    )
                    print(f"[law] recorded duel_slaying by {slayer_cid} on {victim_cid} -> {did}")
        else:
            # Consented duel, no death -> both principals earn `duel_fought`.
            a0 = side_a[0] if side_a else ""
            b0 = side_b[0] if side_b else ""
            if a0 and b0:
                d1 = deeds.record(
                    conn,
                    "duel_fought",
                    a0,
                    victim_id=b0,
                    place_id=room_id,
                    minute=now_i,
                    witnesses=_wit_for(a0, b0),
                )
                d2 = deeds.record(
                    conn,
                    "duel_fought",
                    b0,
                    victim_id=a0,
                    place_id=room_id,
                    minute=now_i,
                    witnesses=_wit_for(b0, a0),
                )
                _add_deed(d1)
                _add_deed(d2)
                print(f"[law] recorded duel_fought for {a0} and {b0} -> {d1}, {d2}")
            # If someone struck a yielding foe in the duel without killing him,
            # that is also an assault.
            for cid, f in fighters.items():
                if isinstance(f, dict) and f.get("struck_yielding"):
                    f_side = f.get("side") or "a"
                    foes = [c for c, of in fighters.items() if (of or {}).get("side") != f_side]
                    foe = foes[0] if foes else primary_victim
                    if foe:
                        did = deeds.record(
                            conn,
                            "assault",
                            cid,
                            victim_id=foe,
                            place_id=room_id,
                            minute=now_i,
                            crime_key="assault",
                            witnesses=_wit_for(cid),
                        )
                        _add_deed(did)
        if kind == "trial" and outcome.get("case_id"):
            _settle_trial_case(conn, str(outcome["case_id"]), outcome, now_i)
        return deed_ids

    # 3. Unlawful fight (`brawl` or `steel`).
    if dead_cids:
        for victim_cid in dead_cids:
            v_side = (fighters.get(victim_cid) or {}).get("side") or "b"
            slayers = [
                c for c, f in fighters.items()
                if (f or {}).get("side") != v_side and not (f or {}).get("dead")
            ]
            if not slayers:
                slayers = [c for c, f in fighters.items() if (f or {}).get("side") != v_side]
            slayer_cid = slayers[0] if slayers else culprit
            slayer_f = fighters.get(slayer_cid) or {}
            death_did = deeds.death_id(victim_cid)
            id_w, unk_w = _wit_split(slayer_cid, slayer_cid, victim_cid)
            did = deeds.record(
                conn,
                "murder",
                slayer_cid,
                victim_id=victim_cid,
                place_id=room_id,
                minute=now_i,
                crime_key="murder",
                witnesses=id_w,
                deed_id=death_did,
            )
            _teach_unknown(did, unk_w)
            _sync_death_deed(conn, did, "murder", slayer_cid, victim_cid, room_id, "murder")
            _add_deed(did)
            print(f"[law] recorded murder by {slayer_cid} on {victim_cid} -> {did}")
            id_guards = [g for g in guards_present if g in id_w]
            if id_guards and did:
                _press_and_maybe_seize(
                    conn,
                    id_guards[0],
                    slayer_cid,
                    did,
                    room_id,
                    now_i,
                    events_out,
                    do_seize=True,
                    culprit_fled=bool(slayer_f.get("fled")),
                    culprit_dead=bool(slayer_f.get("dead")),
                    locations=locations,
                )
        return deed_ids

    # Non-lethal unlawful fight.
    max_sev = max(
        [int((f or {}).get("sev_dealt") or 0) for f in fighters.values()]
        + [int((f or {}).get("sev_taken") or 0) for f in fighters.values()]
        + [0]
    )
    non_guard_steel = any(
        _is_steel_weapon((f or {}).get("weapon") or "fists")
        for cid, f in fighters.items()
        if cid not in guards_present
    )
    any_steel = (kind == "steel") or bool(drew_first) or non_guard_steel
    guards_won_restrain = (
        ended_by == "restrained"
        and bool(guards_present)
        and (
            not winner_side
            or any((fighters.get(g) or {}).get("side") == winner_side for g in guards_in_fight)
            or bool((fighters.get(culprit) or {}).get("restrained"))
        )
    )
    against_officer_or_lord = bool(primary_victim and _is_officer_or_lord(conn, primary_victim))

    if max_sev >= 2 or any_steel or guards_won_restrain or against_officer_or_lord:
        if culprit and primary_victim:
            culprit_f = fighters.get(culprit) or {}
            id_w, unk_w = _wit_split(culprit, culprit)
            # Masked bite ambush that already recorded its masked bite deed:
            # do not record an overlapping named assault over it.
            if not (is_bite_esc and is_masked and not id_w):
                did = deeds.record(
                    conn,
                    "assault",
                    culprit,
                    victim_id=primary_victim,
                    place_id=room_id,
                    minute=now_i,
                    crime_key="assault",
                    witnesses=id_w,
                )
                _teach_unknown(did, unk_w)
                _add_deed(did)
                if max_sev >= 2 and primary_victim in id_w:
                    _set_grudge(conn, primary_victim, culprit)
                print(f"[law] recorded assault by {culprit} on {primary_victim} -> {did}")
                # Guards press only what they stepped into: steel drawn, or their own
                # restraint (user 10-28: a fist fight draws onlookers, not the law;
                # the victim may still press the deed himself, as any knower may).
                id_guards = [g for g in guards_present if g in id_w]
                if id_guards and did and (any_steel or guards_won_restrain):
                    _press_and_maybe_seize(
                        conn,
                        id_guards[0],
                        culprit,
                        did,
                        room_id,
                        now_i,
                        events_out,
                        do_seize=bool(guards_won_restrain or culprit_f.get("restrained")),
                        culprit_fled=bool(culprit_f.get("fled")),
                        culprit_dead=bool(culprit_f.get("dead")),
                        locations=locations,
                    )
    else:
        # Fists-only brawl, max_sev <= 1, no death, not against an officer/lord.
        if culprit:
            id_w, unk_w = _wit_split(culprit, culprit, primary_victim)
            did = deeds.record(
                conn,
                "brawl",
                culprit,
                partner_ids=(primary_victim,) if primary_victim else (),
                place_id=room_id,
                minute=now_i,
                witnesses=id_w,
            )
            _teach_unknown(did, unk_w)
            _add_deed(did)
            print(f"[law] recorded brawl for {culprit} (partner={primary_victim}) -> {did}")

    return deed_ids


# ---------------------------------------------------------------------------
# 4. Formal challenges (`challenge`)
# ---------------------------------------------------------------------------

def _char_traits_and_martial(conn, cid: str) -> tuple[set[str], int]:
    if not cid or conn is None:
        return set(), 8
    row = _one(
        conn,
        "MATCH (c:Character {id: $id}) "
        "RETURN c.visible_traits, c.hidden_traits, c.physical_traits",
        {"id": cid},
    )
    traits = set()
    if row:
        for lst in row:
            for t in (lst or []):
                if t:
                    traits.add(str(t))
    try:
        from db import skills
        martial = int(skills.skill_of(conn, cid, "martial") or 8)
    except Exception:
        martial = 8
    return traits, martial


def _room_of_char(conn, cid: str, locations=None) -> str:
    if not cid or conn is None:
        return ""
    locs = _live_locations() if locations is None else locations
    if isinstance(locs, dict) and cid in locs and locs[cid]:
        return str(locs[cid])
    row = _one(
        conn,
        "MATCH (c:Character {id: $id})-[:LOCATED_IN]->(l:LocationNode) "
        "RETURN l.id ORDER BY l.id LIMIT 1",
        {"id": cid},
    )
    return str(row[0] or "") if row else ""


def challenge(conn, challenger_cid, target_cid, kind, now_min) -> dict:
    """Evaluate a formal duel challenge (`duel_first_blood`, `duel_yield`,
    `duel_death`) from `challenger_cid` to `target_cid`.
    Returns `{"accepted": bool, "reason": str, "deed_id": str | None}`."""
    if not challenger_cid or not target_cid or challenger_cid == target_cid or conn is None:
        return {"accepted": False, "reason": "invalid", "deed_id": None}
    if _is_dead(conn, challenger_cid) or _is_dead(conn, target_cid):
        return {"accepted": False, "reason": "dead", "deed_id": None}

    t_traits, t_martial = _char_traits_and_martial(conn, target_cid)
    _c_traits, c_martial = _char_traits_and_martial(conn, challenger_cid)
    room_id = _room_of_char(conn, target_cid) or _room_of_char(conn, challenger_cid)
    onl = (
        onlookers(conn, room_id, exclude={challenger_cid, target_cid}, now_min=now_min)
        if room_id
        else {"guards": [], "watchers": []}
    )
    witnesses = (onl.get("guards") or []) + (onl.get("watchers") or [])

    in_court = False
    try:
        import parley_session
        in_court = bool(parley_session.formal_is_court())
    except Exception:
        in_court = False
    before_crowd = in_court or len(witnesses) >= 4

    bold = bool({"Brave", "Wrathful", "Proud", "Arrogant", "Vengeful"} & t_traits)
    craven = "Craven" in t_traits
    t_is_ruler = _is_ruler(conn, target_cid)
    c_is_ruler = _is_ruler(conn, challenger_cid)

    if craven:
        accepted, reason = False, "craven"
    elif t_is_ruler and not c_is_ruler and not ({"Brave", "Wrathful"} & t_traits):
        accepted, reason = False, "station"
    elif bold:
        accepted, reason = True, "nature"
    elif t_martial >= 12 or t_martial >= c_martial:
        accepted, reason = True, "martial"
    elif (t_martial <= 6 or t_martial + 3 < c_martial) and not before_crowd:
        accepted, reason = False, "outmatched"
    else:
        roll = h01(f"challenge|{challenger_cid}|{target_cid}|{int(now_min)}")
        accepted = roll < (0.75 if before_crowd else 0.5)
        reason = "court_honour" if (accepted and before_crowd) else ("honour" if accepted else "prudence")

    if accepted:
        print(f"[law] {target_cid} accepted {challenger_cid}'s {kind} challenge ({reason})")
        return {"accepted": True, "reason": reason, "deed_id": None}

    if reason == "station" or kind == "duel_death":
        print(f"[law] {target_cid} refused {challenger_cid}'s {kind} challenge ({reason}, no shame)")
        return {"accepted": False, "reason": reason, "deed_id": None}

    from db import deeds
    did = deeds.record(
        conn,
        "refused_challenge",
        target_cid,
        victim_id=challenger_cid,
        place_id=room_id,
        minute=int(now_min or 0),
        witnesses=witnesses,
    )
    print(f"[law] {target_cid} refused {challenger_cid}'s {kind} challenge ({reason}) -> {did}")
    return {"accepted": False, "reason": reason, "deed_id": did}


# ---------------------------------------------------------------------------
# 5. Trial by combat (`trial_by_combat` & court session hooks)
# ---------------------------------------------------------------------------

def demand_trial_by_combat(case_id: str = "*", flag: bool = True) -> None:
    """Set or clear the session-level trial-by-combat flag for `case_id`
    (or `'*'` for the currently called court case)."""
    key = str(case_id or "*")
    if flag:
        _TRIAL_DEMANDED.add(key)
    else:
        _TRIAL_DEMANDED.discard(key)
        if key != "*":
            _TRIAL_DEMANDED.discard("*")


def is_trial_demanded(case_id: str = "") -> bool:
    """True when the session-level flag has been set for `case_id`."""
    return bool((case_id and str(case_id) in _TRIAL_DEMANDED) or ("*" in _TRIAL_DEMANDED))


def _is_noble_or_knight(conn, cid: str) -> bool:
    if not cid or conn is None:
        return False
    try:
        from db import justice_engine as je
        if je._is_noble(conn, cid):
            return True
    except Exception:
        pass
    row = _one(
        conn,
        "MATCH (c:Character {id: $id}) RETURN coalesce(c.is_noble, false), c.roles",
        {"id": cid},
    )
    if not row:
        return False
    if row[0]:
        return True
    roles = [str(r or "") for r in (row[1] or [])]
    return any("knight" in r.lower() for r in roles)


def can_trial_by_combat(conn, case, *, locations=None, court_room: str | None = None) -> bool:
    """True when `case` is eligible for trial by combat:
    - The case is open and undoomed (`shire` or `hall`);
    - The accused is a living noble or knight;
    - The accuser is alive (and present if `court_room` and `locations` track them)."""
    if conn is None or not case:
        return False
    from db import justice_engine as je
    if isinstance(case, str):
        case = je.case_of(conn, case)
    if not isinstance(case, dict):
        return False
    if case.get("state") not in ("accused", "grievance", "bound_over"):
        return False
    det = case.get("detail_obj") or {}
    if det.get("doom_applied"):
        return False
    accused = case.get("accused_id") or ""
    accuser = case.get("accuser_id") or case.get("victim_id") or ""
    if not accused or not accuser or accused == accuser:
        return False
    if _is_dead(conn, accused) or _is_dead(conn, accuser):
        return False
    if not _is_noble_or_knight(conn, accused):
        return False
    if court_room and isinstance(locations, dict) and accuser in locations:
        if locations.get(accuser) != court_room:
            return False
    return True


def wants_trial_by_combat(conn, case) -> bool:
    """True when an NPC accused demands trial by combat by nature:
    `Brave`, `Wrathful`, or `Proud`/`Arrogant` with `martial >= accuser's`."""
    if conn is None or not case:
        return False
    from db import justice_engine as je
    if isinstance(case, str):
        case = je.case_of(conn, case)
    if not isinstance(case, dict):
        return False
    accused = case.get("accused_id") or ""
    accuser = case.get("accuser_id") or case.get("victim_id") or ""
    if not accused or not accuser:
        return False
    if je._is_player_cid(conn, accused):
        return is_trial_demanded(case.get("id") or "")
    a_traits, a_martial = _char_traits_and_martial(conn, accused)
    _u_traits, u_martial = _char_traits_and_martial(conn, accuser)
    if not ({"Brave", "Wrathful", "Proud", "Arrogant"} & a_traits):
        return False
    return a_martial >= u_martial


def should_trial_by_combat(conn, case, *, locations=None, court_room: str | None = None) -> bool:
    """True when `case` is eligible for trial by combat AND either the session
    flag was set for it or an NPC accused demands it against an NPC accuser."""
    if not can_trial_by_combat(conn, case, locations=locations, court_room=court_room):
        return False
    from db import justice_engine as je
    if isinstance(case, str):
        case = je.case_of(conn, case)
    cid = (case or {}).get("id") or ""
    if is_trial_demanded(cid) or bool(((case or {}).get("detail_obj") or {}).get("trial_by_combat_demanded")):
        return True
    accused = (case or {}).get("accused_id") or ""
    accuser = (case or {}).get("accuser_id") or (case or {}).get("victim_id") or ""
    # Automatic NPC demand only when neither combatant is the Player (the
    # Player's choice comes from the chip / session flag).
    if je._is_player_cid(conn, accused) or je._is_player_cid(conn, accuser):
        return False
    return wants_trial_by_combat(conn, case)


def _trial_champion(conn, accuser_cid: str, fort_id: str = "", *, exclude_cid: str = "") -> str:
    """Return the fighter for the accuser's side in a trial by combat: the
    accuser himself, or, if he is not the player, his household's (or the
    fort's) best martial living soul serving him."""
    if not accuser_cid or conn is None:
        return accuser_cid
    from db import justice_engine as je
    if je._is_player_cid(conn, accuser_cid):
        return accuser_cid

    _tr, best_m = _char_traits_and_martial(conn, accuser_cid)
    best_cid = accuser_cid

    cand_rows = _rows(
        conn,
        "MATCH (c:Character) "
        "WHERE (coalesce(c.serves_cid, '') = $a OR coalesce(c.council_of, '') = $a) "
        "AND coalesce(c.is_dead, false) = false "
        "RETURN c.id, coalesce(c.martial, 5), c.roles ORDER BY c.id",
        {"a": accuser_cid},
    )
    if not cand_rows and fort_id:
        fort_locs = {fort_id}
        frontier = [fort_id]
        for _ in range(3):
            if not frontier:
                break
            nxt = [
                r[0] for r in _rows(
                    conn,
                    "MATCH (p:LocationNode)-[:CONTAINS]->(ch:LocationNode) "
                    "WHERE p.id IN $ids RETURN ch.id ORDER BY ch.id",
                    {"ids": frontier},
                )
                if r and r[0] and r[0] not in fort_locs
            ]
            fort_locs.update(nxt)
            frontier = nxt
        cand_rows = _rows(
            conn,
            "MATCH (c:Character)-[:LOCATED_IN]->(l:LocationNode) "
            "WHERE l.id IN $locs AND coalesce(c.is_dead, false) = false "
            "AND coalesce(c.serves_cid, '') IN ['', $a] "
            "RETURN c.id, coalesce(c.martial, 5), c.roles ORDER BY c.id",
            {"locs": sorted(fort_locs), "a": accuser_cid},
        )

    for cid, m, roles in cand_rows:
        if not cid or cid == exclude_cid or cid == accuser_cid:
            continue
        rlist = [str(r or "") for r in (roles or [])]
        if "Player" in rlist:
            continue
        if _unconscious_or_dying(conn, cid):
            continue
        m_val = int(m if m is not None else 5)
        if m_val > best_m:
            best_m = m_val
            best_cid = str(cid)
    return best_cid


def _settle_trial_case(conn, case_id: str, outcome: dict, now_min: int) -> dict | None:
    """Settle `case_id` from a `"trial"` fight `outcome` exactly once (guarded
    on `doom_applied`). If the accused died in the trial, no gaol/hanging doom
    is applied to the corpse."""
    if conn is None or not case_id or not isinstance(outcome, dict):
        return None
    from db import justice_engine as je

    fresh = je.case_of(conn, case_id) if isinstance(case_id, str) else case_id
    if not isinstance(fresh, dict):
        return None
    cid = fresh["id"]
    det = fresh.get("detail_obj") or {}
    if det.get("doom_applied") or fresh.get("state") == "settled":
        tbc = det.get("trial_by_combat") or {}
        doom = det.get("doom") or {}
        return {
            "ok": True,
            "case_id": cid,
            "winner": tbc.get("winner", ""),
            "loser": tbc.get("loser", ""),
            "champion": tbc.get("champion", ""),
            "verdict": tbc.get("verdict", ""),
            "doom": doom,
            "outcome": outcome,
        }

    accused = fresh.get("accused_id") or ""
    accuser = fresh.get("accuser_id") or fresh.get("victim_id") or ""
    fighters = outcome.get("fighters") or {}
    f_acc = fighters.get(accused) or {}
    acc_side = f_acc.get("side") or "a"
    other_cids = [c for c, f in fighters.items() if (f or {}).get("side") != acc_side]
    champ = other_cids[0] if other_cids else accuser
    f_usr = fighters.get(champ) or fighters.get(accuser) or {}
    w_side = outcome.get("winner_side") or ""

    if w_side == acc_side or (
        not w_side
        and not f_acc.get("dead")
        and not f_acc.get("yielded")
        and (f_usr.get("dead") or f_usr.get("yielded"))
    ):
        winner = accused
        loser = champ or accuser
        verdict = "acquitted"
    else:
        winner = champ or accuser
        loser = accused
        verdict = "guilty"

    now_i = int(now_min or 0)
    d_ord = max(1, now_i // 1440)
    court = "shire" if (fresh.get("court") == "shire" or fresh.get("state") == "bound_over") else "hall"
    by = "shire" if court == "shire" else "moot"

    det["trial_by_combat"] = {
        "case_id": cid,
        "winner": winner,
        "loser": loser,
        "champion": champ,
        "verdict": verdict,
        "fight_id": outcome.get("fight_id") or "",
        "minute": now_i,
    }
    fresh["detail_obj"] = det
    je._save_case_detail(conn, fresh)

    accused_dead = bool(f_acc.get("dead")) or _is_dead(conn, accused)
    if verdict == "acquitted":
        je.apply_doom(conn, fresh, "acquit", by=by, at_abs=now_i)
    elif accused_dead:
        je._settle(
            conn,
            fresh,
            "slain_in_trial",
            d_ord,
            {"slain_in_trial": True, "minute": now_i},
            by=by,
        )
    elif court == "shire":
        je.shire_doom_guilty(conn, fresh, fresh.get("county_id") or "", d_ord, [])
    else:
        je._doom_guilty(conn, fresh, fresh.get("county_id") or "", d_ord, [], "moot")

    settled = je.case_of(conn, cid) or fresh
    s_det = settled.get("detail_obj") or {}
    doom = s_det.get("doom") or {}
    if isinstance(s_det.get("trial_by_combat"), dict):
        s_det["trial_by_combat"]["doom"] = doom
        settled["detail_obj"] = s_det
        je._save_case_detail(conn, settled)
    print(
        f"[law] trial_by_combat on {cid}: {accused} vs {champ} (accuser={accuser}) -> "
        f"winner={winner} verdict={verdict} doom={doom.get('kind')}"
    )
    return {
        "ok": True,
        "case_id": cid,
        "winner": winner,
        "loser": loser,
        "champion": champ,
        "verdict": verdict,
        "doom": doom,
        "outcome": outcome,
    }


def trial_by_combat(conn, case_id, now_min) -> dict:
    """Run a `"trial"` fight between the accused and the accuser (or his
    champion) of `case_id` and settle the case through the court's own verdict
    path (`acquitted` or `guilty`).
    Returns `{"ok": bool, "winner": cid, "verdict": "acquitted" | "guilty", ...}`."""
    if conn is None or not case_id:
        return {"ok": False, "reason": "no case"}
    from db import fight
    from db import justice_engine as je

    case = je.case_of(conn, case_id) if isinstance(case_id, str) else case_id
    if not isinstance(case, dict):
        return {"ok": False, "reason": "no such matter"}
    if not can_trial_by_combat(conn, case):
        return {"ok": False, "reason": "trial by combat is not open on this matter"}

    cid = case["id"]
    accused = case["accused_id"]
    accuser = case.get("accuser_id") or case.get("victim_id") or ""
    now_i = int(now_min or 0)
    # The player never has his trial fought for him by the NPC rules: his is an
    # interactive fight started from his chip (B6-api), whose end settles the case.
    if je._is_player_cid(conn, accused) or je._is_player_cid(conn, accuser):
        return {
            "ok": False,
            "trial_pending": True,
            "case_id": cid,
            "reason": "the lord's trial is fought by his own hand",
        }

    demand_trial_by_combat(cid, False)
    champ = _trial_champion(conn, accuser, case.get("fort_id") or "", exclude_cid=accused)
    room_id = (
        _room_of_char(conn, accused)
        or _room_of_char(conn, champ)
        or _room_of_char(conn, accuser)
        or (case.get("fort_id") or "")
    )
    w_acc = arms.weapon_of(conn, accused)
    w_ch = arms.weapon_of(conn, champ)
    weapons = {
        accused: "sword" if w_acc == "fists" else w_acc,
        champ: "sword" if w_ch == "fists" else w_ch,
    }
    outcome = fight.quick(
        conn,
        [accused],
        [champ],
        kind="trial",
        room_id=room_id,
        now_min=now_i,
        aims={accused: "sport", champ: "sport"},
        weapons=weapons,
        case_id=cid,
    )
    outcome["case_id"] = cid
    res = _settle_trial_case(conn, cid, outcome, now_i)
    if res:
        return res
    return {"ok": False, "reason": "settlement failed"}


# ---------------------------------------------------------------------------
# 6. Tavern and hall brawl joiners (`brawl_joiners`)
# ---------------------------------------------------------------------------

def _has_drunk_or_wrathful(conn, cid: str, now_min: int) -> bool:
    traits, _m = _char_traits_and_martial(conn, cid)
    if "Wrathful" in traits or "Drunk" in traits or "Drunkard" in traits:
        return True
    try:
        from db import temp_traits_engine as tte
        active = tte.get_active_temp_traits(conn, cid, int(now_min or 0)) or []
        if any(isinstance(t, dict) and t.get("trait") == "Drunk" for t in active):
            return True
    except Exception:
        pass
    return False


def brawl_joiners(conn, fight, now_min, *, locations=None) -> list[tuple[str, str]]:
    """Check awake non-guard onlookers in `fight['room_id']`: a soul with
    `Drunk`, `Wrathful`, or `opinion >= 40` of a fighter has a seeded chance
    (`h01(f"brawl_join|{cid}|{fight_id}") < 0.35`) to jump in on his
    friend's side with `"fists"` and `aim = "hurt"`.
    Returns `[(cid, side), ...]`."""
    if not isinstance(fight, dict) or fight.get("ended") or conn is None:
        return []
    if (fight.get("kind") or "brawl") != "brawl":
        return []
    room_id = fight.get("room_id") or ""
    if not room_id:
        return []
    fighters = fight.get("fighters") or {}
    side_a = list(fight.get("a") or [])
    side_b = list(fight.get("b") or [])
    in_fight = set(side_a) | set(side_b) | set(fighters.keys())

    onl = onlookers(conn, room_id, exclude=in_fight, locations=locations, now_min=now_min)
    watchers = onl.get("watchers") or []
    if not watchers:
        return []

    from db import justice_engine as je
    fight_id = str(fight.get("fight_id") or "brawl")
    fids = list(in_fight)
    out: list[tuple[str, str]] = []

    for cid in watchers:
        if je._is_player_cid(conn, cid):
            continue
        ops = {}
        if fids:
            for fid, score in _rows(
                conn,
                "MATCH (x:Character {id: $c})-[e:OPINION_OF]->(y:Character) "
                "WHERE y.id IN $fids RETURN y.id, coalesce(e.score, 0) ORDER BY y.id",
                {"c": cid, "fids": fids},
            ):
                ops[fid] = int(score or 0)
        best_a = max([ops.get(c, 0) for c in side_a] or [0])
        best_b = max([ops.get(c, 0) for c in side_b] or [0])
        max_op = max(best_a, best_b)

        if max_op < 40 and not _has_drunk_or_wrathful(conn, cid, int(now_min or 0)):
            continue
        if h01(f"brawl_join|{cid}|{fight_id}") >= 0.35:
            continue

        if best_a > best_b:
            side = "a"
        elif best_b > best_a:
            side = "b"
        else:
            side = "a" if h01(f"brawl_side|{cid}|{fight_id}") < 0.5 else "b"
        out.append((cid, side))
        print(f"[law] brawl joiner {cid} jumps into {fight_id} on side {side}")

    return out


# ---------------------------------------------------------------------------
# 7. Arm-wrestling (`arm_wrestle`)
# ---------------------------------------------------------------------------

def _brawn_mod(traits: set[str]) -> int:
    mod = 0
    if {"Herculean", "Giant"} & traits:
        mod += 2
    elif {"Strong", "Brawny"} & traits:
        mod += 1
    if {"Frail", "Weak", "Puny"} & traits:
        mod -= 1
    return mod


# The pair memory: {frozenset({a, b}): game minute} of the last bout, decline
# or lapse between them. In memory only (a moment, not history): it resets with
# the process, and a bout is never a deed row. Written by
# `record_arm_wrestle_attempt` (handshake._settle_arm_wrestle, a lapsed offer),
# read by `arm_wrestle_barred` ("cooldown": the moment has passed).
_PAIR_BOUT_AT: dict = {}
ARM_WRESTLE_COOLDOWN_MIN = 60


def record_arm_wrestle_attempt(a, b, now_min) -> None:
    """Remember that `a` and `b` just had a bout, or one was declined or
    lapsed, so the same pair does not square up again within the hour."""
    if a and b and a != b:
        _PAIR_BOUT_AT[frozenset((a, b))] = int(now_min or 0)


def _room_of(conn, cid, locations=None):
    """The room `cid` stands in: the caller's map, then the live map, then the
    LOCATED_IN row (the same order fight._in_room reads). None = unknown."""
    if locations is not None and locations.get(cid):
        return str(locations.get(cid))
    try:
        import move_engine
        live = move_engine._get_locations()
        if isinstance(live, dict) and live.get(cid):
            return str(live.get(cid))
    except Exception:
        pass
    try:
        res = conn.execute(
            "MATCH (c:Character {id: $cid})-[:LOCATED_IN]->(l:LocationNode) "
            "WHERE coalesce(l.type, '') <> 'Structure' "
            "RETURN l.id ORDER BY l.id LIMIT 1",
            {"cid": str(cid)})
        return res.get_next()[0] if res.has_next() else None
    except Exception as exc:
        print(f"[law] arm_wrestle room read skipped: {exc}")
        return None


def same_room(conn, a, b, locations=None) -> bool:
    """False only when BOTH souls' rooms are known and differ (a challenger
    called away mid-offer must not settle a bout, or move coin, across
    rooms). An unknown room bars nothing."""
    ra, rb = _room_of(conn, a, locations), _room_of(conn, b, locations)
    if not ra or not rb or ra == rb:
        return True
    try:
        from db import earshot as _ear_sr
        locs = dict(locations) if isinstance(locations, dict) else {}
        locs.setdefault(a, ra)
        locs.setdefault(b, rb)
        if _ear_sr.street_of(ra) is not None:
            return bool(_ear_sr.at_hand(ra, b, locs))
        if _ear_sr.street_of(rb) is not None:
            return bool(_ear_sr.at_hand(rb, a, locs))
        return bool(_ear_sr.co_present(ra, b, locs))
    except Exception:
        return False


def arm_wrestle_barred(conn, a, b, now_min, *, check_cooldown=False) -> str:
    """Why an arm-wrestle between `a` (the challenger) and `b` cannot be held,
    or '' when it can: 'child' (either is a KNOWN minor - an unknown age is not
    fenced here, it is no romance), 'asleep' / 'lying' (EITHER lies down or
    sleeps, on a bed or the floor), 'held' (either is bound in a pose - with a
    third soul, or with each other: let go first), 'seated_apart' (both sit,
    on different furnishings: neither can reach the other's hand), 'cooldown'
    (the pair had a bout, a refusal or a lapse inside the last
    ARM_WRESTLE_COOLDOWN_MIN game minutes: the moment has passed - read ONLY
    with `check_cooldown=True`, the NPC-initiated sites: the pair memory
    stops an NPC from pestering, it never bars the lord's own offer, so a
    rematch is his to make). The
    backstop under the offer's token guard (main._execute_player_tokens) and the
    HTTP route. Never raises: a read that throws bars nothing."""
    try:
        from db import ages as _ages
        from db import contact_engine as _ce
        got = _ce.ages_of(conn, (a, b))
        if any(_ages.is_minor(got.get(c)) for c in (a, b)):
            return "child"
    except Exception as exc:
        print(f"[law] arm_wrestle age read skipped: {exc}")
    try:
        from db import verb_law as _vl
        if any(_vl._asleep(conn, c, int(now_min or 0)) for c in (a, b)):
            return "asleep"
    except Exception as exc:
        print(f"[law] arm_wrestle sleep read skipped: {exc}")
    try:
        from db import bind_gate as _bg
        from db import idle_engine as _ie
        from db import pose_book as _pb
        recs = {c: _bg._book_rec(conn, c, int(now_min or 0)) for c in (a, b)}
        if any(_bg._is_lying(r) for r in recs.values()):
            return "lying"
        for c in (a, b):
            if _ie.pose_of(c) or _bg.bound_pose(c):
                return "held"
        if all(r and r.get("verb") == "sit" for r in recs.values()):
            base_a, _s = _pb.split_slot(recs[a].get("station"))
            base_b, _s = _pb.split_slot(recs[b].get("station"))
            if base_a and base_b and base_a != base_b:
                return "seated_apart"
    except Exception as exc:
        print(f"[law] arm_wrestle pose read skipped: {exc}")
    last = _PAIR_BOUT_AT.get(frozenset((a, b))) if check_cooldown else None
    if last is not None and 0 <= int(now_min or 0) - int(last) < ARM_WRESTLE_COOLDOWN_MIN:
        return "cooldown"
    return ""


def arm_wrestle(conn, a, b, wager, now_min, *, locations=None) -> dict:
    """Zero-injury tavern contest (spec B5: `d20 + 4 Strong - 4 Frail + martial//4`,
    best of three bouts). Moves `wager` pence from loser to winner via
    `purse.transfer` (coin-conserving).
    Returns `{"winner": cid, "loser": cid, "wager": int, "margin": int}`."""
    if not a or not b or a == b or conn is None:
        return {
            "ok": False,
            "reason": "invalid contestants",
            "winner": "",
            "loser": "",
            "wager": 0,
            "margin": 0,
        }
    if _is_dead(conn, a) or _is_dead(conn, b):
        return {
            "ok": False,
            "reason": "dead",
            "winner": "",
            "loser": "",
            "wager": 0,
            "margin": 0,
        }
    _barred = arm_wrestle_barred(conn, a, b, now_min)
    if not _barred and not same_room(conn, a, b, locations):
        _barred = "apart"   # one has left the room: nothing moves
    if _barred:
        return {
            "ok": False,
            "reason": _barred,
            "winner": "",
            "loser": "",
            "wager": 0,
            "margin": 0,
        }
    amt = max(0, int(wager or 0))
    if amt > 0:
        bal_a = max(0, int(coin.balance(conn, (coin.CHAR, a)) or 0))
        bal_b = max(0, int(coin.balance(conn, (coin.CHAR, b)) or 0))
        if bal_a < amt or bal_b < amt:
            return {
                "ok": False,
                "reason": "insufficient funds",
                "winner": "",
                "loser": "",
                "wager": 0,
                "margin": 0,
            }

    traits_a, martial_a = _char_traits_and_martial(conn, a)
    traits_b, martial_b = _char_traits_and_martial(conn, b)

    def _arm_mod(traits, martial):
        return (4 if "Strong" in traits else 0) - (4 if "Frail" in traits else 0) \
            + max(0, int(martial)) // 4

    mod_a = _arm_mod(traits_a, martial_a)
    mod_b = _arm_mod(traits_b, martial_b)

    now_i = int(now_min or 0)
    wins_a = 0
    wins_b = 0
    margin_sum = 0

    for bout in (1, 2, 3):
        ra = _d20(f"arm_wrestle|{a}|{b}|{now_i}|{bout}|a") + mod_a
        rb = _d20(f"arm_wrestle|{a}|{b}|{now_i}|{bout}|b") + mod_b
        diff = ra - rb
        if diff > 0 or (diff == 0 and h01(f"arm_wrestle|{a}|{b}|{now_i}|{bout}|tie") < 0.5):
            wins_a += 1
            margin_sum += max(1, diff)
        else:
            wins_b += 1
            margin_sum -= max(1, -diff)
        if wins_a == 2 or wins_b == 2:
            break

    if wins_a >= wins_b:
        winner, loser = a, b
        margin = max(1, margin_sum)
    else:
        winner, loser = b, a
        margin = max(1, -margin_sum)

    moved = 0
    if amt > 0 and winner and loser and winner != loser:
        moved = amt
        coin.transfer(conn, (coin.CHAR, loser), (coin.CHAR, winner), moved, "arm_wrestle")

    print(f"[law] arm_wrestle {a} vs {b}: winner={winner} wager={moved} margin={margin}")
    return {
        "ok": True,
        "winner": winner,
        "loser": loser,
        "wager": int(moved),
        "margin": int(margin),
    }
