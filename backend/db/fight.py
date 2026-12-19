"""The Fight Engine (Epic B, Phase B2-core).

Resolves personal combat in up to 5 exchanges per fight using deterministic
seeded dice (`random.Random(f"{fight_id}:{n}:{cid}")`).

All world writes go through:
- `conditions.add` (wounds) and `conditions.note_exertion` (exertion)
- `death_engine.kill` (lawful duel deaths: duel_first_blood, duel_yield, duel_death, trial)
- `crime_actions.murder(..., open_fight=True)` (unlawful open-fight killings)
- `fight_law.guards_join` (per exchange) and `fight_law.record` (fight end)
- `GameState.fight_state` (JSON string for the player's interactive fight,
  never written inside an open transaction, and always cleared BEFORE any
  call that may kill the player).
"""

import copy
import datetime
import json
import math
import random

_ALTERS = [
    "ALTER TABLE GameState ADD fight_state STRING DEFAULT ''",
]

VALID_KINDS = (
    "brawl",
    "steel",
    "duel_first_blood",
    "duel_yield",
    "duel_death",
    "trial",
)

LAWFUL_DUEL_KINDS = ("duel_first_blood", "duel_yield", "duel_death", "trial")

VALID_AIMS = ("hurt", "kill", "subdue", "defend", "sport")

VALID_PLAYER_MOVES = (
    "strike",
    "guard",
    "restrain",
    "flee",
    "yield",
    "spare",
    "finish",
    "taunt",
    "shout",
    "feed",
    "feed_drain",
    "feed_kill",
)

MAX_EXCHANGES = 5

# Fallback weapon table matching B3 spec when db.arms is not yet loaded.
_DEFAULT_WEAPONS = {
    "fists": {"dl": 0, "lethal": 0.0,  "reach": 0, "label": "fists"},
    "bite":  {"dl": 1, "lethal": 0.25, "reach": 0, "label": "bite"},
    "knife": {"dl": 1, "lethal": 0.30, "reach": 0, "label": "knife"},
    "club":  {"dl": 1, "lethal": 0.10, "reach": 1, "label": "club"},
    "axe":   {"dl": 2, "lethal": 0.35, "reach": 1, "label": "axe"},
    "spear": {"dl": 2, "lethal": 0.30, "reach": 3, "label": "spear"},
    "sword": {"dl": 2, "lethal": 0.35, "reach": 2, "label": "sword"},
    "great": {"dl": 3, "lethal": 0.45, "reach": 2, "label": "great weapon"},
}

# Severity dealt indexed by band and weapon damage level (dl 0..3).
# Note: fists (dl 0) graze deals 0 wound severity (4 stress only).
_SEV_TABLE = {
    "miss":    (0, 0, 0, 0),
    "graze":   (0, 1, 1, 2),
    "hit":     (1, 2, 2, 3),
    "hard":    (1, 2, 3, 3),
    "telling": (2, 4, 4, 4),
}

_PENALTY_BY_SEV = {0: 0, 1: 0, 2: 1, 3: 3, 4: 6}
_HP_COST_BY_SEV = {1: 3, 2: 10, 3: 20, 4: 35}
_COND_FOREVER = 10**15


def configure(conn):
    """Ensure GameState.fight_state column exists (outside any transaction)."""
    if conn is None:
        return
    if getattr(conn, "__dict__", {}).get("_sov_ddl_fight"):
        return
    for stmt in _ALTERS:
        try:
            conn.execute(stmt)
        except Exception:
            pass
    if hasattr(conn, "__dict__"):
        conn.__dict__["_sov_ddl_fight"] = True


# ---------------------------------------------------------------------------
# Seeded RNG helper (shared by DB path and simulate)
# ---------------------------------------------------------------------------

# Narration helpers: the strip speaks to the lord as "you" (second person,
# verbs in the second form); everyone else by name, a struck NPC as "them".
_BAND_VERB = {
    "graze": ("grazes", "graze"),
    "hit": ("strikes", "strike"),
    "hard": ("batters", "batter"),
    "telling": ("lands a telling blow on", "land a telling blow on"),
}


def _nm(f: dict) -> str:
    return "You" if f.get("is_player") else (f.get("name") or f.get("cid") or "Someone")


def _obj(f: dict) -> str:
    return "you" if f.get("is_player") else (f.get("name") or f.get("cid") or "someone")


def _pron(f: dict) -> str:
    return "you" if f.get("is_player") else "them"


def _poss(f: dict) -> str:
    if f.get("is_player"):
        return "your"
    g = str(f.get("gender") or f.get("sex") or "").strip().lower()
    if g.startswith("f"):
        return "her"
    if g.startswith("m"):
        return "his"
    return "their"


def _vb(f: dict, third: str, second: str) -> str:
    return second if f.get("is_player") else third


def _rng(fight_id: str, n: int, cid: str = "") -> random.Random:
    """One deterministic RNG helper for all fight dice."""
    return random.Random(f"{fight_id}:{n}:{cid}")


# The talk after a fight (B8). fight.py never imports fight_api: the router
# registers a callback here, and `start` (a new player fight) and `abandon`
# (an abandoned fight never opens a talk) call it to drop the last-fight record.
_RESET_HOOKS: list = []


def add_reset_hook(fn) -> None:
    if fn not in _RESET_HOOKS:
        _RESET_HOOKS.append(fn)


def _notify_reset(why: str) -> None:
    for fn in list(_RESET_HOOKS):
        try:
            fn(why)
        except Exception as exc:
            print(f"[fight] reset hook skipped: {exc}")


# THE END HOOKS (Epic C2 part 2): a module that wants to hear how a fight ended
# (plot_strike: a blade ambush's plot is settled by it) registers here. Called
# once per fight, right after _record_fight_law, at every completion site; a
# hook's error never unsettles the teardown.
_END_HOOKS: list = []


def add_end_hook(fn) -> None:
    if fn not in _END_HOOKS:
        _END_HOOKS.append(fn)


def _notify_end(conn, outcome, now_min, events_out, locations) -> None:
    # A plot's ambush fight can end after a restart that emptied _END_HOOKS:
    # the plot module registers its settlement here, lazily (no import cycle).
    try:
        from db import plot_strike
        plot_strike._ensure_fight_hook()
    except Exception as exc:
        print(f"[fight] plot hook not registered: {exc}")
    if (outcome.get("meta") or {}).get("tourney_id"):
        try:
            from db import tournaments as _tr; _tr._ensure_fight_hook()
        except Exception:
            pass
    for fn in list(_END_HOOKS):
        try:
            fn(conn, outcome, int(now_min), events_out=events_out, locations=locations)
        except Exception as exc:
            print(f"[fight] end hook skipped: {exc}")


# ---------------------------------------------------------------------------
# Lazy bridges to sibling modules (arms, conditions, fight_law)
# ---------------------------------------------------------------------------

def _weapons_table() -> dict:
    try:
        from db import arms
        tbl = getattr(arms, "WEAPONS", None)
        if isinstance(tbl, dict) and tbl:
            return tbl
    except Exception:
        pass
    return _DEFAULT_WEAPONS


def _weapon_info(weapon_key: str) -> dict:
    tbl = _weapons_table()
    w = tbl.get(weapon_key) or _DEFAULT_WEAPONS.get(weapon_key) or _DEFAULT_WEAPONS["fists"]
    return {
        "dl": int(w.get("dl", 0)),
        "lethal": float(w.get("lethal", 0.0)),
        "reach": int(w.get("reach", 0)),
        "label": str(w.get("label") or weapon_key or "fists"),
    }


def _is_steel(weapon_key: str) -> bool:
    """True for drawn steel (`dl >= 1`), excluding natural `'bite'`."""
    wk = str(weapon_key or "fists").strip().lower()
    return wk != "bite" and _weapon_info(wk)["dl"] >= 1


def _arms_of(conn, cid: str) -> tuple[str, int, bool]:
    """Return (weapon_key, protection, has_shield) for cid outside any txn."""
    if conn is None or not cid:
        return ("fists", 0, False)
    try:
        from db import arms
        w = arms.weapon_of(conn, cid) or "fists"
        p = int(arms.protection_of(conn, cid) or 0)
        s = bool(arms.shield_of(conn, cid))
        return (w, p, s)
    except Exception:
        return ("fists", 0, False)


def _merge_wound_sev(old_sev: int, new_sev: int) -> int:
    if old_sev <= 0:
        return min(4, max(0, int(new_sev)))
    if new_sev <= 0:
        return min(4, max(0, int(old_sev)))
    bump = 1 if min(old_sev, new_sev) >= 2 else 0
    return min(4, max(old_sev, new_sev) + bump)


def _cond_sev(entry: dict) -> int:
    if not isinstance(entry, dict):
        return 0
    c = entry.get("cond")
    if isinstance(c, dict) and "sev" in c:
        return int(c["sev"] or 0)
    if "sev" in entry:
        return int(entry["sev"] or 0)
    if "severity" in entry:
        return int(float(entry["severity"] or 0))
    return 0


def _worst_sev(conds: list) -> int:
    if not conds:
        return 0
    try:
        from db import conditions
        return int(conditions.worst_sev(conds))
    except Exception:
        return max((_cond_sev(c) for c in conds), default=0)


def _roll_penalty(conds: list) -> int:
    if not conds:
        return 0
    try:
        from db import conditions
        return int(conditions.roll_penalty(conds))
    except Exception:
        return max((_PENALTY_BY_SEV.get(_cond_sev(c), 0) for c in conds), default=0)


def _conditions_of(conn, cid: str) -> list[dict]:
    if conn is None or not cid:
        return []
    try:
        from db import conditions
        return list(conditions.conditions_of(conn, cid) or [])
    except Exception:
        pass
    try:
        res = conn.execute(
            "MATCH (c:Character {id: $id}) RETURN c.temp_traits",
            {"id": cid},
        )
        if not res.has_next():
            return []
        raw = res.get_next()[0]
        items = json.loads(raw) if raw else []
        return [it for it in items if isinstance(it, dict) and "cond" in it]
    except Exception:
        return []


def _apply_wound_to_fighter_conds(fighter: dict, sev: int, now_min: int,
                                  striker: str, fists: bool, detail: str):
    """Merge a wound of `sev` into the fighter's in-memory `conds` list."""
    if sev <= 0:
        return
    conds = list(fighter.get("conds") or [])
    found = False
    for entry in conds:
        c = entry.get("cond") if isinstance(entry, dict) else None
        if (isinstance(entry, dict) and entry.get("trait") == "Wounded") or (
            isinstance(c, dict) and c.get("kind") == "wound"
        ):
            old_sev = _cond_sev(entry)
            merged_sev = _merge_wound_sev(old_sev, sev)
            if not isinstance(c, dict):
                c = {
                    "kind": "wound",
                    "sev": merged_sev,
                    "progress": 0.0,
                    "hp_lost": _HP_COST_BY_SEV.get(sev, 0),
                    "fists": bool(fists),
                    "treated_until": 0,
                    "abed": False,
                    "bed_min": 0,
                    "exert_day": 0,
                    "by": striker or "",
                    "at": int(now_min),
                    "doom_day": 0,
                    "death_h": 0.0,
                }
                entry["cond"] = c
            else:
                c["sev"] = merged_sev
                c["progress"] = float(c.get("progress", 0.0)) * 0.5
                c["hp_lost"] = int(c.get("hp_lost", 0)) + _HP_COST_BY_SEV.get(sev, 0)
                c["fists"] = bool(c.get("fists", True) and fists)
                c["by"] = striker or c.get("by", "")
                c["at"] = int(now_min)
            entry["trait"] = "Wounded"
            entry["severity"] = float(merged_sev)
            entry["detail"] = detail
            found = True
            break
    if not found:
        conds.insert(0, {
            "trait": "Wounded",
            "until_min": _COND_FOREVER,
            "source": "fight",
            "severity": float(sev),
            "detail": detail,
            "cond": {
                "kind": "wound",
                "sev": int(sev),
                "progress": 0.0,
                "hp_lost": _HP_COST_BY_SEV.get(sev, 0),
                "fists": bool(fists),
                "treated_until": 0,
                "abed": False,
                "bed_min": 0,
                "exert_day": 0,
                "by": striker or "",
                "at": int(now_min),
                "doom_day": 0,
                "death_h": 0.0,
            },
        })
    fighter["conds"] = conds


def _write_wound(conn, cid: str, sev: int, now_min: int, *, striker: str,
                 fists: bool, detail: str):
    """Write wound via conditions.add (with fallback if conditions.py is absent)."""
    if conn is None or not cid or sev <= 0:
        return
    try:
        from db import conditions
        conditions.add(
            conn,
            cid,
            "wound",
            int(sev),
            int(now_min),
            source="fight",
            detail=detail,
            by=striker or "",
            fists=bool(fists),
        )
        return
    except ImportError:
        pass
    except Exception as exc:
        print(f"[fight] conditions.add error for {cid}: {exc}")
        return

    # Fallback when conditions.py is not yet present in worktree
    try:
        from db import temp_traits_engine as tte
        tte.ensure_temp_traits_schema(conn)
        res = conn.execute(
            "MATCH (c:Character {id: $id}) RETURN c.temp_traits, coalesce(c.health, 100)",
            {"id": cid},
        )
        if not res.has_next():
            return
        raw, cur_hp = res.get_next()
        cur_hp = int(cur_hp if cur_hp is not None else 100)
        items = json.loads(raw) if raw else []
        cost = _HP_COST_BY_SEV.get(int(sev), 0)
        new_hp = min(cur_hp, max(10, cur_hp - cost))
        merged = False
        for it in items:
            if isinstance(it, dict) and it.get("trait") == "Wounded":
                c = it.get("cond") or {}
                old_sev = int(c.get("sev", it.get("severity", 1)) or 1)
                new_sev = _merge_wound_sev(old_sev, int(sev))
                it["until_min"] = _COND_FOREVER
                it["source"] = "fight"
                it["severity"] = float(new_sev)
                it["detail"] = detail
                it["cond"] = {
                    "kind": "wound",
                    "sev": new_sev,
                    "progress": float(c.get("progress", 0.0)) * 0.5,
                    "hp_lost": int(c.get("hp_lost", 0)) + (cur_hp - new_hp),
                    "fists": bool(c.get("fists", True) and fists),
                    "treated_until": int(c.get("treated_until", 0)),
                    "abed": bool(c.get("abed", False)),
                    "bed_min": int(c.get("bed_min", 0)),
                    "exert_day": int(c.get("exert_day", 0)),
                    "by": striker or "",
                    "at": int(now_min),
                    "doom_day": 0,
                    "death_h": 0.0,
                }
                merged = True
                break
        if not merged:
            items.append({
                "trait": "Wounded",
                "until_min": _COND_FOREVER,
                "source": "fight",
                "severity": float(sev),
                "detail": detail,
                "cond": {
                    "kind": "wound",
                    "sev": int(sev),
                    "progress": 0.0,
                    "hp_lost": cur_hp - new_hp,
                    "fists": bool(fists),
                    "treated_until": 0,
                    "abed": False,
                    "bed_min": 0,
                    "exert_day": 0,
                    "by": striker or "",
                    "at": int(now_min),
                    "doom_day": 0,
                    "death_h": 0.0,
                },
            })
        conn.execute(
            "MATCH (c:Character {id: $id}) SET c.temp_traits = $tt, c.health = $hp",
            {"id": cid, "tt": json.dumps(items), "hp": int(new_hp)},
        )
        print(f"[cond] {cid} wounded (sev {sev}, {detail}) hp {cur_hp}->{new_hp}")
    except Exception as exc:
        print(f"[fight] fallback wound write failed for {cid}: {exc}")


def _note_exertion(conn, cid: str, now_min: int):
    if conn is None or not cid:
        return
    day_ord = max(1, int(now_min) // 1440)
    try:
        from db import drama_engine as de
        day_ord = de.date_of_abs(int(now_min)).toordinal()
    except Exception:
        pass
    try:
        from db import conditions
        conditions.note_exertion(conn, cid, day_ord)
    except ImportError:
        pass
    except Exception as exc:
        print(f"[fight] note_exertion failed for {cid}: {exc}")


def _guards_join(conn, fight: dict, now_min: int, locations=None) -> list:
    if conn is None:
        return []
    try:
        from db import fight_law
        joined = fight_law.guards_join(conn, fight, int(now_min), locations=locations)
        return list(joined or [])
    except ImportError:
        print("[fight] fight_law not available; skipping guards_join")
        return []
    except Exception as exc:
        print(f"[fight] guards_join skipped: {exc}")
        return []


def _record_fight_law(conn, outcome: dict, now_min: int, events_out, locations=None) -> list:
    if conn is None:
        return []
    try:
        from db import fight_law
        return list(fight_law.record(conn, outcome, int(now_min), events_out, locations=locations) or [])
    except Exception as exc:
        print(f"[fight] fight_law.record skipped: {exc}")
    return []


def _ground_fight_aftermath(conn, outcome: dict, now_min: int, locations=None, deed_ids=None) -> list:
    """Mint fallback brawl/knockout deed, bruise state, stress/mood shift, and witness STMs."""
    fighters = (outcome or {}).get("fighters") or {}
    if conn is None or not fighters: return []
    now_i, room_id = int(now_min or 0), str(outcome.get("room_id") or "")
    fight_id, kind = str(outcome.get("fight_id") or f"fight_{now_i}"), str(outcome.get("kind") or "brawl")
    ended_by, winner_side = str(outcome.get("ended_by") or "out"), str(outcome.get("winner_side") or "")
    any_out, dids, wits = (any(bool((f or {}).get("out")) for f in fighters.values()) or ended_by == "out"), [str(d) for d in (deed_ids or ()) if d], []
    try:
        from db import fight_law
        onl = fight_law.onlookers(conn, room_id, exclude=set(fighters), locations=locations, now_min=now_i) if room_id else {}
        wits = list(dict.fromkeys((onl.get("guards") or []) + (onl.get("watchers") or [])))
    except Exception: pass
    sa, sb = [c for c, f in fighters.items() if (f or {}).get("side") == "a"], [c for c, f in fighters.items() if (f or {}).get("side") == "b"]
    try:
        from db import deeds
        a0, b0 = (sa[0] if sa else next(iter(fighters))), (sb[0] if sb else "")
        if not dids and kind in ("brawl", "steel") and not (outcome.get("meta") or {}).get("tourney_id"):
            if (did := deeds.record(conn, "brawl", a0, partner_ids=(b0,) if b0 else (), place_id=room_id, minute=now_i, facts=(["knockout"] if any_out else []), witnesses=wits)): dids.append(did)
        elif dids and any_out and (d0 := deeds.get(conn, dids[0])) and "knockout" not in (d0.get("facts") or ()):
            conn.execute("MATCH (d:Deed {id: $d}) SET d.facts = $f", {"d": dids[0], "f": ",".join(list(d0.get("facts") or ()) + ["knockout"])})
    except Exception as exc: print(f"[fight] aftermath deed skipped: {exc}")
    for cid, f in fighters.items():
        if not isinstance(f, dict) or f.get("dead"): continue
        is_out = bool(f.get("out"))
        is_loser = bool(is_out or f.get("yielded") or f.get("fled") or (winner_side and f.get("side") != winner_side))
        if is_out or int(f.get("sev_taken") or 0) >= 1:
            try:
                from db import conditions
                if conditions.worst_sev(conditions.conditions_of(conn, cid)) == 0:
                    conditions.add(conn, cid, "wound", 1, now_i, source="brawl",
                                   detail=("bruised and dishevelled after being knocked out in a brawl" if is_out else "bruised and dishevelled from a brawl"), fists=True, hp_cost=0)
            except Exception as exc: print(f"[fight] bruise state skipped for {cid}: {exc}")
        try:
            from db import affect
            affect.feel(conn, cid, stress=(15 if is_out else (10 if is_loser else 6)),
                        mood=("afraid" if f.get("fled") else ("angry" if (is_out or is_loser) else "uneasy")), now_min=now_i, tag="fight", why=f"fight:{ended_by}")
        except Exception: pass
    mids = []
    try:
        import zlib
        from db import drama_engine as _de_fa, town_court as _tc_fa
        day, tod = (_de_fa.date_of_abs(now_i) if now_i >= 1440 else datetime.date(1066, 1, 1)), now_i % 1440
        rrow = _one(conn, "MATCH (l:LocationNode {id: $r}) RETURN coalesce(l.name, '')", {"r": room_id}) if room_id else None
        room_nm, all_cids, names = (rrow[0] if rrow and rrow[0] else "the room"), list(dict.fromkeys(list(fighters) + wits[:12])), {}
        res = conn.execute("MATCH (c:Character) WHERE c.id IN $ids RETURN c.id, coalesce(c.name, '') ORDER BY c.id", {"ids": all_cids})
        while res.has_next(): r_id, r_nm = res.get_next(); names[r_id] = r_nm or "someone"
        a_nm, b_nm = (names.get(sa[0], "someone") if sa else "someone"), (names.get(sb[0], "someone") if sb else "someone")
        ko_nm, did0 = next((names.get(c, "") for c, f in fighters.items() if (f or {}).get("out")), ""), (dids[0] if dids else "")
        for cid in all_cids:
            if (fighters.get(cid) or {}).get("dead"): continue
            if cid in fighters:
                f, foe_nm = fighters[cid], (b_nm if fighters[cid].get("side") == "a" else a_nm)
                txt = (f"I fought {foe_nm} in {room_nm} and was knocked out, left bruised and dishevelled." if f.get("out")
                       else (f"I fought {foe_nm} in {room_nm} and {'knocked them out' if any_out else 'won the fight'}." if (winner_side and f.get("side") == winner_side)
                             else f"I came to blows with {foe_nm} in {room_nm} ({ended_by})."))
            else:
                txt = f"I saw {a_nm} and {b_nm} fight in {room_nm}; {ko_nm + ' was knocked out.' if ko_nm else 'it ended (' + ended_by + ').'}"
            if (m_id := _tc_fa.write_short_memory(conn, f"mem_fight_{zlib.crc32(f'{fight_id}|{cid}'.encode()):08x}", cid, txt, day, tod, deed_id=did0, about_cids=fighters, room_id=room_id)):
                mids.append(m_id)
    except Exception as exc: print(f"[fight] aftermath memories skipped: {exc}")
    return mids


# ---------------------------------------------------------------------------
# Fighter loading & DB helpers
# ---------------------------------------------------------------------------

def _one(conn, query: str, params: dict | None = None):
    res = conn.execute(query, params or {})
    return res.get_next() if res.has_next() else None


def _age_of(conn, cid: str) -> int:
    """Compute character's age (using vampire.apparent_age for vampires; default 30)."""
    if conn is None or not cid:
        return 30
    try:
        row = _one(conn, "MATCH (c:Character {id: $id}) RETURN c.dob, c.physique, c.hidden_traits", {"id": cid})
        dob = row[0] if row else None
        if dob is None:
            return 30
        if isinstance(dob, str):
            dob = datetime.date.fromisoformat(dob[:10])
        d_row = _one(conn, "MATCH (g:GameState) RETURN g.current_date")
        today = d_row[0] if d_row and d_row[0] else datetime.date(1066, 1, 1)
        if isinstance(today, str):
            today = datetime.date.fromisoformat(today[:10])
        age = max(0, today.year - dob.year - ((today.month, today.day) < (dob.month, dob.day)))
        from db import vampire as _vamp
        return int(_vamp.apparent_age(row[1], age)) if _vamp.is_vampire(row[2]) else age
    except Exception:
        return 30


def _in_room(conn, cid: str, room_id: str, locations=None) -> bool:
    """Return True if `cid` is located in `room_id`."""
    if not room_id:
        return True
    if locations is not None:
        if cid in locations:
            return locations.get(cid) == room_id
    try:
        import move_engine
        live_locs = move_engine._get_locations()
        if isinstance(live_locs, dict) and cid in live_locs and room_id in live_locs.values():
            return live_locs.get(cid) == room_id
    except Exception:
        pass
    try:
        row = _one(
            conn,
            "MATCH (c:Character {id: $id})-[:LOCATED_IN]->(l:LocationNode) "
            "RETURN l.id ORDER BY l.id LIMIT 1",
            {"id": cid},
        )
        if not row or not row[0]:
            return False
        loc_id = row[0]
        if loc_id == room_id:
            return True
        # Walk CONTAINS 1 or 2 hops (LOCATED_IN does not nest; CONTAINS does).
        c1 = _one(
            conn,
            "MATCH (:LocationNode {id: $p})-[:CONTAINS]->(:LocationNode {id: $r}) "
            "RETURN 1 LIMIT 1",
            {"p": loc_id, "r": room_id},
        )
        if c1:
            return True
        c2 = _one(
            conn,
            "MATCH (:LocationNode {id: $p})-[:CONTAINS]->(:LocationNode)"
            "-[:CONTAINS]->(:LocationNode {id: $r}) RETURN 1 LIMIT 1",
            {"p": loc_id, "r": room_id},
        )
        return bool(c2)
    except Exception:
        return True


def _default_aim(kind: str) -> str:
    if kind == "duel_death":
        return "kill"
    if kind == "duel_first_blood":
        return "sport"
    return "hurt"


def _load_fighter(conn, cid: str, side: str, *, kind: str, aim: str,
                  weapon_override: str | None, now_min: int) -> dict | None:
    """Build a Fighter dict from the database for `cid`."""
    row = _one(
        conn,
        "MATCH (c:Character {id: $id}) RETURN c.name, c.roles, "
        "coalesce(c.is_dead, false), c.visible_traits, c.hidden_traits, "
        "c.physical_traits, c.gender",
        {"id": cid},
    )
    if not row:
        return None
    name, roles, is_dead, vis, hid, phys, gender = (
        row[0] or cid,
        list(row[1] or []),
        bool(row[2]),
        list(row[3] or []),
        list(row[4] or []),
        list(row[5] or []),
        str(row[6] or ""),
    )
    from db import skills
    from db import temp_traits_engine as tte

    martial = int(skills.skill_of(conn, cid, "martial") or 0)
    active_temps = tte.get_active_temp_traits(conn, cid, int(now_min)) or []
    temp_names = [t.get("trait") for t in active_temps if isinstance(t, dict) and t.get("trait")]
    keep_temps = [t for t in ("Drunk", "Sun-sick", "Drained") if t in temp_names]

    traits = list(dict.fromkeys(vis + hid + phys + keep_temps))
    age = _age_of(conn, cid)
    conds = _conditions_of(conn, cid)
    arm_weapon, prot, shield = _arms_of(conn, cid)
    try:
        from db import vampire as _vamp
        is_vamp = bool(_vamp.is_vampire(hid))
    except Exception:
        is_vamp = "Vampire" in hid

    if weapon_override:
        weapon = weapon_override
    elif kind == "brawl":
        weapon = "fists"
    else:
        weapon = arm_weapon or "fists"
        if kind == "trial" and weapon == "fists":
            weapon = "sword"

    try: from db import witch_craft as _wc; hex_pen = int(_wc.hex_penalty_for(conn, cid) or 0)
    except Exception: hex_pen = 0
    is_player = "Player" in roles
    return {
        "cid": cid,
        "name": name,
        "gender": gender,
        "side": side,
        "aim": aim if aim in VALID_AIMS else _default_aim(kind),
        "martial": max(0, min(20, martial)),
        "traits": traits,
        "age": age,
        "weapon": weapon,
        "prot": max(0, min(5, int(prot))),
        "shield": bool(shield),
        "conds": conds,
        "hex_pen": hex_pen,
        "is_player": is_player,
        "is_vampire": is_vamp,
        "down": False,
        "held_by": "",
        "out": False,
        "dead": is_dead,
        "yielded": False,
        "fled": False,
        "spared": False,
        "sev_dealt": 0,
        "sev_taken": 0,
        "struck_yielding": False,
        "last_struck_by": "",
        "eldest_kin": "",
    }


def _fighter_from_spec(spec: dict, side: str, kind: str, default_cid: str) -> dict:
    """Normalize a DB-free fighter dict for simulate()."""
    cid = str(spec.get("cid") or default_cid)
    traits = list(spec.get("traits") or [])
    if spec.get("drunk") and "Drunk" not in traits:
        traits.append("Drunk")
    if spec.get("weapon"):
        w = str(spec["weapon"])
    elif kind == "brawl":
        w = "fists"
    elif kind in ("duel_first_blood", "duel_yield", "duel_death", "trial"):
        w = "sword"
    else:
        w = "fists"
    prot = int(spec.get("prot", spec.get("protection", 0)) or 0)
    aim = str(spec.get("aim") or _default_aim(kind))
    return {
        "cid": cid,
        "name": str(spec.get("name") or cid),
        "gender": str(spec.get("gender") or spec.get("sex") or ""),
        "side": side,
        "aim": aim if aim in VALID_AIMS else _default_aim(kind),
        "martial": max(0, min(20, int(spec.get("martial", 8)))),
        "traits": traits,
        "age": int(spec.get("age", 30)),
        "weapon": w,
        "prot": max(0, min(5, prot)),
        "shield": bool(spec.get("shield", False)),
        "conds": copy.deepcopy(list(spec.get("conds") or [])),
        "hex_pen": int(spec.get("hex_pen", 0) or 0),
        "is_player": False,
        "is_vampire": bool(spec.get("is_vampire")) or ("Vampire" in traits),
        "down": bool(spec.get("down", False)),
        "held_by": str(spec.get("held_by") or ""),
        "out": bool(spec.get("out", False)),
        "dead": bool(spec.get("dead", False)),
        "yielded": bool(spec.get("yielded", False)),
        "fled": bool(spec.get("fled", False)),
        "spared": bool(spec.get("spared", False)),
        "sev_dealt": 0,
        "sev_taken": 0,
        "struck_yielding": False,
        "last_struck_by": "",
        "eldest_kin": "",
    }


# ---------------------------------------------------------------------------
# Dice & Combat Rules (shared by DB path and simulate)
# ---------------------------------------------------------------------------

def _trait_mod(fighter: dict, *, strike: bool = False) -> int:
    """Compute trait + age modifier T for a fighter."""
    traits = set(fighter.get("traits") or [])
    mod = 0
    if "Strong" in traits:
        mod += 2
    if "Brave" in traits:
        mod += 1
    if strike and "Wrathful" in traits:
        mod += 1
    if "Frail" in traits:
        mod -= 2
    if "Craven" in traits:
        mod -= 1
    if "Drunk" in traits:
        mod -= 2
    if "Sun-sick" in traits:
        mod -= 2
    if "Drained" in traits:
        mod -= 1
    if "Blind" in traits:
        mod -= 6

    age = fighter.get("age")
    if age is not None:
        age = int(age)
        if age < 14:
            mod -= 4
        elif age >= 70:
            mod -= 3
        elif age >= 60:
            mod -= 1
    return mod


def _is_active(fighter: dict) -> bool:
    """True if fighter is still in the fight (not dead, out, fled, spared, or yielded)."""
    if fighter.get("dead") or fighter.get("out") or fighter.get("fled"):
        return False
    if fighter.get("spared") or fighter.get("yielded"):
        return False
    return True


def _is_standing_and_willing(fighter: dict) -> bool:
    """True if fighter is standing and willing (also not restrained)."""
    if not _is_active(fighter):
        return False
    if fighter.get("held_by"):
        return False
    return True


def _active_foes(fight: dict, side: str) -> list[dict]:
    other = "b" if side == "a" else "a"
    return [
        f for f in fight["fighters"].values()
        if f["side"] == other and _is_active(f)
    ]


def _feed_targets(fight: dict, actor_f: dict | None) -> list[dict]:
    if not actor_f or not actor_f.get("is_vampire") or any(actor_f.get(k) for k in ("dead", "out", "held_by", "down")):
        return []
    other = "b" if actor_f["side"] == "a" else "a"
    return [
        fight["fighters"][c] for c in (list(fight.get("a", [])) + list(fight.get("b", [])))
        if c in fight["fighters"] and fight["fighters"][c]["side"] == other
        and not fight["fighters"][c].get("dead") and not fight["fighters"][c].get("fled")
        and any(fight["fighters"][c].get(k) for k in ("held_by", "down", "out", "yielded"))
    ]


def _goad_active(fight: dict, fighter: dict, n: int) -> bool:
    """True while `fighter` is goaded by a taunt (B8): the exchange lies in
    [goaded_from, goaded_until] AND the taunter is still in the fight. Never
    true on the taunt's own exchange (goaded_from is the next one)."""
    by = fighter.get("goaded_by") if isinstance(fighter, dict) else ""
    if not by:
        return False
    try:
        if not (int(fighter.get("goaded_from", 0)) <= int(n) <= int(fighter.get("goaded_until", 0))):
            return False
    except (TypeError, ValueError):
        return False
    taunter = (fight.get("fighters") or {}).get(by)
    return bool(taunter) and _is_active(taunter)


def _taunt_target(fight: dict, player_f: dict | None) -> dict | None:
    """Whom the player's Taunt is aimed at: the foe he named if standing, else
    the foe who struck him last if standing, else the first standing foe."""
    if not player_f:
        return None
    other = "b" if player_f["side"] == "a" else "a"
    order = [c for c in (list(fight.get("a", [])) + list(fight.get("b", [])))
             if c in fight["fighters"]]
    standing = [fight["fighters"][c] for c in order
                if fight["fighters"][c]["side"] == other
                and _is_standing_and_willing(fight["fighters"][c])]
    if not standing:
        return None
    chosen = str(fight.get("player_target") or "")
    for f in standing:
        if chosen and f["cid"] == chosen:
            return f
    last_by = str(player_f.get("last_struck_by") or "")
    for f in standing:
        if last_by and f["cid"] == last_by:
            return f
    return standing[0]


def _goad_chance(foe: dict) -> float:
    """Chance a taunt snaps a foe's temper; Craven is never goaded."""
    traits = set(foe.get("traits") or [])
    if "Craven" in traits:
        return 0.0
    p = 0.30
    if "Wrathful" in traits:
        p += 0.40
    if "Drunk" in traits:
        p += 0.15
    if "Arrogant" in traits:
        p += 0.10
    if "Calm" in traits:
        p -= 0.20
    if "Patient" in traits:
        p -= 0.15
    return max(0.05, min(0.90, p))


def _pick_target(fighter: dict, foes: list[dict], fight: dict, rng: random.Random) -> dict | None:
    """NPC target rule: the foe who struck him last, else the foe who drew first, else any."""
    if not foes:
        return None
    standing = [f for f in foes if not f.get("held_by")] or foes
    # A goaded foe goes for the one who goaded him (a downed taunter still counts).
    if _goad_active(fight, fighter, int(fight.get("exchange", 0))):
        for f in standing:
            if f["cid"] == fighter.get("goaded_by"):
                return f
    # The player names his own foe (the strip's foe chips); a foe who has gone
    # down or out of reach falls back to the rule below.
    if fighter.get("is_player"):
        chosen = fight.get("player_target") or ""
        for f in foes:
            if chosen and f["cid"] == chosen:
                return f
    last_by = fighter.get("last_struck_by") or ""
    if last_by:
        for f in standing:
            if f["cid"] == last_by:
                return f
    drew_first = fight.get("drew_first") or ""
    if drew_first:
        for f in standing:
            if f["cid"] == drew_first:
                return f
    return standing[rng.randrange(len(standing))]


def _morale_move(fighter: dict, can_flee: bool, fight: dict | None = None,
                 n: int = 0) -> str | None:
    """Check morale rule (all aims except 'kill' and 'subdue').
    Returns 'yield', 'flee', or None. A goaded fighter (B8) neither yields
    nor flees below severity 4 while the goad is active.
    """
    aim = fighter.get("aim") or "hurt"
    if aim in ("kill", "subdue"):
        return None
    worst = max(_worst_sev(fighter.get("conds") or []), int(fighter.get("sev_taken", 0)))
    if worst <= 0:
        return None
    if worst < 4 and fight is not None and _goad_active(fight, fighter, n):
        return None
    traits = set(fighter.get("traits") or [])
    is_craven = "Craven" in traits
    is_hardy = ("Brave" in traits) or ("Wrathful" in traits)

    if is_craven:
        if worst >= 3:
            if can_flee and not fighter.get("down") and not fighter.get("held_by"):
                return "flee"
            return "yield"
        if worst >= 2:
            return "yield"
    elif is_hardy:
        if worst >= 4:
            return "yield"
    else:
        if worst >= 3:
            return "yield"
    return None


def _npc_pick_move(fighter: dict, foes: list[dict], fight: dict, n: int,
                   can_flee: bool, *, exits_barred: bool = False) -> tuple[str, random.Random]:
    """Select an NPC fighter's move and return (move, rng)."""
    rng = _rng(fight["fight_id"], n, fighter["cid"])

    # Check if caught by surprise on exchange 1
    if n == 1 and _is_surprised(fighter, fight):
        return ("surprised", rng)

    # Check morale first (even a downed or restrained soul may Yield)
    m_move = _morale_move(fighter, can_flee, fight, n)
    if m_move is not None:
        return (m_move, rng)

    # Restrained fighters may only Yield or struggle
    if fighter.get("held_by"):
        return ("struggle", rng)

    # Downed fighters spend their next move rising (Yield was still open above)
    if fighter.get("down"):
        return ("rise", rng)

    # Goaded by a taunt: he comes on (a subdue-aim fighter keeps his capped
    # subdue strike, which _resolve_strike applies from the aim).
    if _goad_active(fight, fighter, n):
        return ("strike", rng)

    aim = fighter.get("aim") or "hurt"
    traits = set(fighter.get("traits") or [])
    r = rng.random()

    meta = fight.get("meta") or {}
    if meta.get("ambush_escalation") or meta.get("bite_escalation"):
        if meta.get("bite_escalation") and fighter.get("is_vampire") and fighter.get("side") == "a":
            if aim != "kill" and not (meta.get("stake") == "drain" and "Compassionate" in traits):
                fighter["aim"] = aim = "kill"
            if not fight.get("fed") and _feed_targets(fight, fighter):
                return ("feed", rng)
            if not any(f.get("held_by") or f.get("down") for f in foes):
                return ("restrain" if r < 0.65 else "strike", rng)
        elif fighter.get("side") == "b" or aim == "defend":
            my_dl = _weapon_info(fighter.get("weapon", "fists"))["dl"]
            outmatched = (max((int(f.get("martial", 0)) for f in foes), default=0) >= int(fighter.get("martial", 0)) + 3
                          or (my_dl == 0 and any(_weapon_info(f.get("weapon", "fists"))["dl"] >= 1 for f in foes))
                          or len(foes) > 1 or (any("Strong" in (f.get("traits") or []) for f in foes) and "Strong" not in traits))
            if fight.get("room_id") and not fighter.get("shouted") and (exits_barred or outmatched or "Craven" in traits or my_dl == 0):
                return ("shout", rng)
            if can_flee and not exits_barred and ("Craven" in traits or (outmatched and r < 0.45)):
                return ("flee", rng)
            return ("guard" if (outmatched and r < 0.55) else "strike", rng)

    if aim == "kill":
        return ("strike", rng)
    if aim == "hurt":
        return ("strike" if r < 0.80 else "guard", rng)
    if aim == "subdue":
        foe_holds_steel = any(_is_steel(f.get("weapon", "fists")) for f in foes)
        return ("strike" if foe_holds_steel else "restrain", rng)
    if aim == "defend":
        my_dl = _weapon_info(fighter.get("weapon", "fists"))["dl"]
        foe_holds_steel = any(_is_steel(f.get("weapon", "fists")) for f in foes)
        if "Craven" in traits and my_dl == 0 and foe_holds_steel and can_flee:
            return ("flee", rng)
        return ("strike" if r < 0.60 else "guard", rng)
    if aim == "sport":
        return ("strike" if r < 0.65 else "guard", rng)
    return ("strike" if r < 0.80 else "guard", rng)


def _npc_spares_yielder(fighter: dict) -> bool:
    """NPC: spare unless aim 'kill' and (Sadistic or Wrathful or Vengeful) and not Compassionate."""
    if fighter.get("aim") != "kill":
        return True
    traits = set(fighter.get("traits") or [])
    if "Compassionate" in traits:
        return True
    if traits & {"Sadistic", "Wrathful", "Vengeful"}:
        return False
    return True


def _is_surprised(fighter: dict, fight: dict) -> bool:
    s = str(fight.get("surprise") or "")
    if not s:
        return False
    if s == fighter["cid"]:
        # If surprise names a fighter on side 'b', that fighter is surprised;
        # if it names a fighter on side 'a' (the initiator), side 'b' is surprised.
        return fighter["side"] == "b"
    if s == "b":
        return fighter["side"] == "a"
    # Default: surprise="a" or initiator cid -> side "b" is caught by surprise
    return fighter["side"] == "b"


def _band_for_margin(margin: int) -> str:
    if margin < 0:
        return "miss"
    if margin <= 2:
        return "graze"
    if margin <= 5:
        return "hit"
    if margin <= 8:
        return "hard"
    return "telling"


def _resolve_strike(
    conn,
    fight: dict,
    n: int,
    attacker: dict,
    defender: dict,
    rng: random.Random,
    *,
    def_move: str,
    ganging_bonus: int = 0,
    extra_att_mod: int = 0,
    finish_blow: bool = False,
    now_min: int = 0,
    locations=None,
    events_out=None,
) -> dict:
    """Resolve one strike from `attacker` onto `defender` and return a log entry."""
    w_key = attacker.get("weapon") or "fists"
    w_info = _weapon_info(w_key)
    dl = min(3, max(0, int(w_info["dl"])))
    att_reach = int(w_info["reach"])
    w_label = w_info["label"]

    def_w_info = _weapon_info(defender.get("weapon") or "fists")
    def_reach = int(def_w_info["reach"])

    d20 = rng.randint(1, 20)
    m_att = int(attacker.get("martial", 0)) // 2
    t_att = _trait_mod(attacker, strike=True)
    p_att = _roll_penalty(attacker.get("conds") or [])
    att = d20 + m_att + t_att - p_att + int(round(int(attacker.get("hex_pen") or 0) / 5.0)) + ganging_bonus + extra_att_mod + (6 if finish_blow else 0)
    # A taunt's goad (B8): the goaded striker comes on in fury (+1).
    if not finish_blow and _goad_active(fight, attacker, n):
        att += 1

    was_down = bool(defender.get("down"))
    was_restrained = bool(defender.get("held_by"))
    was_surprised = (n == 1 and _is_surprised(defender, fight)) or (def_move == "surprised")

    m_def = int(defender.get("martial", 0)) // 2
    if was_surprised and not finish_blow:
        def_val = 10 + m_def - 4
    else:
        t_def = _trait_mod(defender, strike=False)
        p_def = _roll_penalty(defender.get("conds") or [])
        guard_bonus = 0
        if not finish_blow and def_move == "guard":
            guard_bonus = 4 + (2 if defender.get("shield") else 0)
        down_pen = 4 if was_down else 0
        rest_pen = 6 if was_restrained else 0
        reach_bon = 1 if (def_reach - att_reach >= 2) else 0
        def_val = 10 + m_def + t_def - p_def + guard_bonus - down_pen - rest_pen + reach_bon
    def_val += int(round(int(defender.get("hex_pen") or 0) / 5.0))
    # ...and a goaded defender has dropped his guard (-3).
    if not finish_blow and _goad_active(fight, defender, n):
        def_val -= 3

    prot = int(defender.get("prot", 0))
    soak = math.ceil(prot / 2) if dl == 0 else prot
    margin = att - def_val - soak
    band = _band_for_margin(margin)

    sev = _SEV_TABLE[band][dl]
    subdue = (attacker.get("aim") == "subdue") and not finish_blow
    _meta = fight.get("meta") or {}
    blunted = bool(_meta.get("tourney_blunted")) and not (_meta.get("outrance") or _meta.get("plot_id") or finish_blow)
    if subdue and sev > 2:
        sev = 2
    elif blunted and sev > 0:
        _cs = max(_worst_sev(defender.get("conds") or []), int(defender.get("sev_taken", 0)))
        sev = min(sev, 1 if _cs >= 3 else (2 if _cs == 2 else 3))

    if finish_blow:
        attacker["struck_yielding"] = True

    knocked_down = False
    killed = False

    if band != "miss":
        defender["last_struck_by"] = attacker["cid"]

    if band == "graze" and dl == 0:
        # Fists graze = 4 stress only
        if conn is not None:
            try:
                from db import affect
                affect.feel(
                    conn,
                    defender["cid"],
                    stress=4,
                    locations=locations,
                    now_min=int(now_min),
                    why="grazed in a fistfight",
                    tag="fight",
                )
            except Exception:
                pass

    if band == "hard":
        if dl == 0:
            defender["down"] = True
            knocked_down = True
        else:
            if rng.random() < 0.50:
                defender["down"] = True
                knocked_down = True
    elif band == "telling":
        defender["down"] = True
        knocked_down = True
        if dl == 0:
            defender["out"] = True
            if not subdue and not blunted and "Strong" in (attacker.get("traits") or []):
                if rng.random() < 0.03:
                    killed = True
        elif blunted:
            defender["out"] = True
        else:
            if not subdue:
                p_lethal = float(w_info["lethal"])
                if was_down or was_restrained or was_surprised:
                    p_lethal += 0.10
                if rng.random() < p_lethal:
                    killed = True

    if sev > 0:
        attacker["sev_dealt"] = _merge_wound_sev(int(attacker.get("sev_dealt", 0)), sev)
        defender["sev_taken"] = _merge_wound_sev(int(defender.get("sev_taken", 0)), sev)
        # The plain words the dossier and the prompt card carry.
        if dl == 0:
            detail = "bruises from a brawl"
        elif w_key == "bite":
            detail = "a bite"
        else:
            art = "an" if w_label[:1].lower() in "aeiou" else "a"
            detail = f"{art} {w_label} wound"
        _apply_wound_to_fighter_conds(
            defender, sev, int(now_min), attacker["cid"], (dl == 0), detail
        )
        if conn is not None:
            _write_wound(
                conn,
                defender["cid"],
                sev,
                int(now_min),
                striker=attacker["cid"],
                fists=(dl == 0),
                detail=detail,
            )

    if killed:
        defender["dead"] = True
        defender["out"] = True
        if conn is not None:
            _apply_kill(
                conn,
                fight,
                striker=attacker["cid"],
                victim=defender,
                weapon_key=w_key,
                now_min=int(now_min),
                locations=locations,
                events_out=events_out,
            )

    # Fixed narration for the strip (the lord is "you"); the dice (band, sev)
    # ride the line's own fields and the [fight] idle log, never the prose.
    A, D = _nm(attacker), _obj(defender)
    hit3, hit2 = _BAND_VERB.get(band, ("strikes", "strike"))
    if w_key == "bite":
        poss_d = "your" if defender.get("is_player") else f"{D}'s"
        poss_a = _poss(attacker)
        text = (
            f"{A} {_vb(attacker, 'lunges', 'lunge')} for {poss_d} throat and {_vb(attacker, 'misses', 'miss')}." if band == "miss" else
            f"{A} {_vb(attacker, 'tears', 'tear')} into {poss_d} throat. {_nm(defender)} {_vb(defender, 'is', 'are')} dead." if killed else
            f"{A} {_vb(attacker, 'sinks', 'sink')} {poss_a} teeth into {D} and {_vb(attacker, 'drags', 'drag')} {_pron(defender)} down." if knocked_down else
            f"{A} {_vb(attacker, 'snaps', 'snap')} at {D}, grazing {poss_d} skin." if band == "graze" else
            f"{A} {_vb(attacker, 'bites', 'bite')} hard into {D}."
        )
    else:
        w_label = f"{_poss(attacker)} {w_label}"
        if band == "miss":
            text = (f"{A} {_vb(attacker, 'swings', 'swing')} at {D} with {w_label} "
                    f"and {_vb(attacker, 'misses', 'miss')}.")
        elif killed:
            text = (f"{A} {_vb(attacker, 'strikes', 'strike')} {D} down with {w_label}. "
                    f"{_nm(defender)} {_vb(defender, 'is', 'are')} dead.")
        elif defender.get("out") and band == "telling" and dl == 0:
            text = f"{A} {_vb(attacker, 'strikes', 'strike')} {D} senseless with {w_label}."
        elif knocked_down:
            text = (f"{A} {_vb(attacker, hit3, hit2)} {D} with {w_label} and "
                    f"{_vb(attacker, 'knocks', 'knock')} {_pron(defender)} down.")
        else:
            text = f"{A} {_vb(attacker, hit3, hit2)} {D} with {w_label}."

    line = {
        "n": int(n),
        "actor": attacker["cid"],
        "move": "finish" if finish_blow else "strike",
        "target": defender["cid"],
        "band": band,
        "sev": int(sev),
        "down": bool(defender.get("down")),
        "dead": bool(defender.get("dead")),
        "text": text,
    }
    if conn is not None:
        print(f"[fight] ex {n}: {text}")
    return line


def _clear_fight_state(conn):
    if conn is None:
        return
    try:
        conn.execute("MATCH (g:GameState) SET g.fight_state = ''")
    except Exception as exc:
        print(f"[fight] failed clearing fight_state: {exc}")


def _save_fight_state(conn, fight: dict):
    if conn is None or (isinstance(fight, dict) and fight.get("player_died")):
        return
    try:
        conn.execute(
            "MATCH (g:GameState) SET g.fight_state = $s",
            {"s": json.dumps(fight)},
        )
    except Exception as exc:
        print(f"[fight] failed saving fight_state: {exc}")


def _apply_kill(conn, fight: dict, *, striker: str, victim: dict,
                weapon_key: str, now_min: int, locations=None, events_out=None):
    """Route a fight death through death_engine.kill (lawful duel) or crime_actions.murder."""
    if conn is None:
        return
    victim_cid = victim["cid"]
    try:
        from db import justice_engine as _je
        victim["eldest_kin"] = _je.eldest_kin(conn, victim_cid) or ""
    except Exception:
        victim.setdefault("eldest_kin", "")

    if victim.get("is_player") or any(f.get("is_player") for f in fight["fighters"].values()):
        if victim.get("is_player"):
            # Clear GameState.fight_state BEFORE any call that may kill the player
            _clear_fight_state(conn)
            fight["player_died"] = True

    kind = fight.get("kind") or "brawl"
    room_id = fight.get("room_id") or ""
    evs = events_out if events_out is not None else []
    striker_f = (fight.get("fighters") or {}).get(striker) or {}
    if (fight.get("meta") or {}).get("tourney_blunted") and not ((fight.get("meta") or {}).get("outrance") or (fight.get("meta") or {}).get("plot_id") or striker_f.get("struck_yielding")):
        return
    lawful_duel = (kind in LAWFUL_DUEL_KINDS) and not bool(striker_f.get("struck_yielding"))

    if lawful_duel:
        from db import death_engine
        print(f"[fight] lawful duel death: {victim_cid} slain by {striker} ({kind})")
        death_engine.kill(
            conn,
            victim_cid,
            "duel",
            at_minute=int(now_min),
            locations=locations,
            events_out=evs,
            killer_cid=striker,
        )
    else:
        from db import crime_actions
        print(f"[fight] unlawful open-fight killing: {victim_cid} slain by {striker} with {weapon_key}")
        try:
            crime_actions.murder(
                conn,
                striker,
                victim_cid,
                room_id,
                locations,
                int(now_min),
                evs,
                weapon=weapon_key,
                open_fight=True,
            )
        except TypeError:
            # Fallback before Wave 2 B2-int adds open_fight=True to crime_actions.murder
            crime_actions.murder(
                conn,
                striker,
                victim_cid,
                room_id,
                locations,
                int(now_min),
                evs,
                weapon=weapon_key,
            )


def _exits_barred(conn, room_id: str, now_min: int = 0) -> bool:
    if conn is None or not room_id:
        return False
    try:
        from db import door_locks as _dl
        return _flee_mode(conn, room_id) == "barred" or bool(_dl.all_exits_barred(conn, room_id, now_minute=int(now_min or 0)))
    except Exception:
        return _flee_mode(conn, room_id) == "barred"


def _line(n: int, actor: str, move: str, text: str, *, target: str = "", band: str = "",
          sev: int = 0, down: bool = False, dead: bool = False) -> dict:
    return {"n": int(n), "actor": actor, "move": move, "target": target,
            "band": band, "sev": int(sev), "down": bool(down), "dead": bool(dead), "text": text}


def _join_fighter(conn, fight: dict, rec: dict, now_min: int, locations, n: int, text: str = "", *, emit: bool = True) -> dict | None:
    cid, side = str(rec.get("cid") or ""), str(rec.get("side") or "b")
    if not cid or cid in fight["fighters"] or side not in ("a", "b"):
        return None
    room_id, froom = fight.get("room_id") or "", rec.get("from_room") or ""
    if room_id and froom and froom != room_id:
        if isinstance(locations, dict):
            locations[cid] = room_id
        try:
            import move_engine
            move_engine.set_npc_live(cid, room_id)
        except Exception:
            pass
    gf = _load_fighter(conn, cid, side, kind=fight.get("kind", "steel" if rec.get("guard") else "brawl"),
                       aim=rec.get("aim") or "defend", weapon_override=None, now_min=int(now_min))
    if not gf or gf.get("dead"):
        return None
    gf["guard"] = bool(rec.get("guard"))
    fight["fighters"][cid] = gf
    if cid not in fight[side]:
        fight[side].append(cid)
    if not emit:
        return None
    txt = text or f"{gf['name']} rushes into the room and joins the fight!"
    print(f"[fight] ex {n}: {txt}")
    return _line(n, cid, "join", txt)


def _resolve_feed(conn, fight: dict, n: int, actor: dict, defender: dict, feed_kind: str,
                  *, now_min: int, locations=None, events_out=None) -> dict:
    fkind = "kill" if str(feed_kind or "").lower() == "kill" else "drain"
    is_vamp = bool(actor.get("is_vampire"))
    if conn is not None and is_vamp:
        try:
            from db import vampire as _vamp
            is_vamp = bool(_vamp.is_vampire_cid(conn, actor["cid"]))
        except Exception:
            pass
    valid = not defender.get("dead") and not defender.get("fled") and any(defender.get(k) for k in ("held_by", "down", "out", "yielded"))
    if not is_vamp or not valid:
        return _line(n, actor["cid"], "feed", f"{_nm(actor)} {_vb(actor, 'lunges', 'lunge')} for {_obj(defender)}, but cannot hold {_pron(defender)}.",
                     target=defender["cid"], band="fail", down=bool(defender.get("down")))
    if fkind == "kill" and defender.get("is_player") and conn is not None:
        _clear_fight_state(conn)
    if conn is not None:
        from db import crime_actions as _ca
        bres = _ca.bite(conn, actor["cid"], defender["cid"], fkind, fight.get("room_id") or "", int(now_min),
                        events_out if events_out is not None else [], willing=False, locations=locations, victim_asleep=False)
    else:
        bres = {"ok": True, "kind": fkind, "died": fkind == "kill"}
    if not (bres or {}).get("ok"):
        return _line(n, actor["cid"], "feed", f"{_nm(actor)} {_vb(actor, 'tries', 'try')} to feed on {_obj(defender)}, but {_vb(actor, 'is', 'are')} thwarted.",
                     target=defender["cid"], band="fail", down=bool(defender.get("down")))
    fight["fed"], poss = True, _poss(actor)
    if bres.get("died"):
        defender["dead"] = defender["out"] = True
        if defender.get("is_player"):
            fight["player_died"] = True
        txt = f"{_nm(actor)} {_vb(actor, 'sinks', 'sink')} {poss} teeth into {_obj(defender)} and {_vb(actor, 'drinks', 'drink')} {_pron(defender)} dry. {_nm(defender)} {_vb(defender, 'is', 'are')} dead."
    else:
        defender["sev_taken"] = _merge_wound_sev(int(defender.get("sev_taken", 0)), 2)
        if "Drained" not in (defender.get("traits") or []):
            defender.setdefault("traits", []).append("Drained")
        if defender.get("yielded"):
            defender["spared"] = True
        txt = f"{_nm(actor)} {_vb(actor, 'sinks', 'sink')} {poss} teeth into {_obj(defender)} and {_vb(actor, 'drinks', 'drink')} deeply."
    if conn is not None:
        print(f"[fight] ex {n}: {txt}")
    return _line(n, actor["cid"], "feed", txt, target=defender["cid"], band="win", sev=2,
                 down=bool(defender.get("down")), dead=bool(defender.get("dead")))


# ---------------------------------------------------------------------------
# Running one exchange
# ---------------------------------------------------------------------------

_OPEN_FLEE_ROOMS = frozenset({"loc_travel_camp_room", "loc_travel_column_room"})
_BARRED_FLEE_ROOMS = frozenset({"loc_travel_deck_room"})
_OUTDOOR_FLEE_TYPES = frozenset({"Settlement", "Village", "Fortification", "Hamlet"})


def _flee_mode(conn, room_id: str) -> str:
    """How Flee resolves on `room_id` (on-foot P2.1a, S3.1/G#8/R-W2 #4):
      'barred' — ship's deck (DECK_ROOM_ID / room_role == 'deck');
      'open'   — outdoor non-Room node (Settlement, Village, Fortification, Hamlet),
                 or door-less open-sky Room (camp, column, wild point with no CONNECTS_TO);
      'doors'  — any Room with doors (indoor rooms, keep courtyards, battlements,
                 wild landmark yards) -> uses affect._adjacent_room as before."""
    rid = str(room_id or "")
    if not rid or conn is None:
        return "doors"
    if rid in _BARRED_FLEE_ROOMS:
        return "barred"
    if rid in _OPEN_FLEE_ROOMS:
        return "open"
    try:
        row = _one(
            conn,
            "MATCH (l:LocationNode {id: $id}) RETURN coalesce(l.type, ''), coalesce(l.blob, '')",
            {"id": rid},
        )
    except Exception:
        return "doors"
    if not row:
        return "doors"
    ltype, raw_blob = str(row[0] or ""), str(row[1] or "")
    if ltype in _OUTDOOR_FLEE_TYPES:
        return "open"
    if ltype == "Room":
        role = ""
        skind = ""
        if raw_blob:
            try:
                b = json.loads(raw_blob)
                if isinstance(b, dict):
                    role = str(b.get("room_role") or "")
                    st = b.get("style")
                    if isinstance(st, dict):
                        skind = str(st.get("kind") or "")
            except Exception:
                role = ""
                skind = ""
        if role == "deck":
            return "barred"
        if role == "wild":
            return "open"
        if role == "plaza" or skind == "plaza":
            try:
                prow = _one(
                    conn,
                    "MATCH (s:LocationNode)-[:CONTAINS]->(r:LocationNode {id: $id}) "
                    "WHERE s.type = 'Structure' "
                    "RETURN coalesce(s.name, ''), coalesce(s.blob, '') "
                    "ORDER BY s.id LIMIT 1",
                    {"id": rid},
                )
                import move_engine as _me_fm
                if not prow or not _me_fm._is_fish_market_struct(prow[0], prow[1]):
                    return "open"
            except Exception:
                return "open"
    return "doors"


def _run_exchange(
    conn,
    fight: dict,
    *,
    player_move: str | None = None,
    now_min: int = 0,
    locations=None,
    events_out=None,
    force_player_flee: bool = False,
    feed_kind: str = "drain",
) -> list[dict]:
    """Execute one exchange of `fight` and return the new log lines."""
    room_id = fight.get("room_id") or ""

    # If awaiting player's spare / finish / feed decision on a yielding foe:
    if fight.get("awaiting_yield") and player_move in ("spare", "finish", "feed"):
        n = int(fight.get("exchange", 1))
        lines = []
        player_f = next((f for f in fight["fighters"].values() if f.get("is_player")), None)
        if player_f:
            other_side = "b" if player_f["side"] == "a" else "a"
            yielders = [
                f for f in fight["fighters"].values()
                if f["side"] == other_side and (f.get("yielded") or f.get("out"))
                and not f.get("spared") and not f.get("dead")
                and not f.get("yield_resolved")
            ]
            rng = _rng(fight["fight_id"], n, player_f["cid"] + ":fin")
            if player_move == "feed":
                pt = str(fight.get("player_target") or "")
                picked = [yf for yf in yielders if yf.get("cid") == pt] if pt else []
                for yf in (picked or yielders[:1]):
                    yf["yield_resolved"] = True
                    lines.append(_resolve_feed(
                        conn, fight, n, player_f, yf, feed_kind,
                        now_min=now_min, locations=locations, events_out=events_out))
            else:
                for yf in yielders:
                    yf["yield_resolved"] = True
                    if player_move == "spare":
                        if not yf.get("out"):
                            yf["spared"] = True
                        txt = f"{_nm(player_f)} {_vb(player_f, 'spares', 'spare')} {_obj(yf)}."
                        ln = {
                            "n": n,
                            "actor": player_f["cid"],
                            "move": "spare",
                            "target": yf["cid"],
                            "band": "",
                            "sev": 0,
                            "down": bool(yf.get("down")),
                            "dead": False,
                            "text": txt,
                        }
                        if conn is not None:
                            print(f"[fight] ex {n}: {txt}")
                        lines.append(ln)
                    else:
                        ln = _resolve_strike(
                            conn,
                            fight,
                            n,
                            player_f,
                            yf,
                            rng,
                            def_move="yield",
                            finish_blow=True,
                            now_min=now_min,
                            locations=locations,
                            events_out=events_out,
                        )
                        lines.append(ln)
        fight["awaiting_yield"] = False
        fight["log"].extend(lines)
        _check_fight_end(fight)
        return lines

    n = int(fight.get("exchange", 0)) + 1
    fight["exchange"] = n
    lines: list[dict] = []

    # Step 0: Guards join, pending shout joiners arrive, and door batterers slam barred doors
    if conn is not None:
        for item in _guards_join(conn, fight, now_min, locations=locations):
            if item and len(item) >= 3:
                _join_fighter(conn, fight, {"cid": item[0], "side": item[1], "aim": item[2] or "subdue", "guard": True},
                              now_min, locations, n, emit=False)
                print(f"[fight] guard {item[0]} joined side {item[1]} (aim {item[2]})")
        for rec in list(fight.pop("pending_joiners", None) or []):
            jln = _join_fighter(conn, fight, rec, now_min, locations, n)
            if jln:
                lines.append(jln)
        if fight.get("door_batterers") and room_id:
            from db import door_locks as _dl
            still, broken = [], set()
            for b in list(fight.get("door_batterers") or []):
                if not isinstance(b, dict) or not b.get("cid") or b["cid"] in fight["fighters"]:
                    continue
                fr = b.get("from_room") or ""
                if fr in broken:
                    jln = _join_fighter(conn, fight, b, now_min, locations, n, f"{b.get('name', 'Someone')} pours through the broken door!")
                    if jln:
                        lines.append(jln)
                    continue
                res = _dl.force_barred_door(conn, fr, room_id, b["cid"], int(now_min),
                                            progress=int(b.get("progress", 0)), rng=_rng(fight["fight_id"], n, b["cid"] + ":door"))
                lines.append(_line(n, b["cid"], "batter", res["text"], band="win" if res["broken"] else "fail"))
                print(f"[fight] ex {n}: {res['text']}")
                if res["broken"]:
                    broken.add(fr)
                    _join_fighter(conn, fight, b, now_min, locations, n, emit=False)
                else:
                    b["progress"] = int(res["progress"])
                    still.append(b)
            fight["door_batterers"] = still

    # Note exertion for all active fighters
    if conn is not None:
        for cid, f in fight["fighters"].items():
            if not f.get("dead"):
                _note_exertion(conn, cid, now_min)

    # Update drew_first if not yet set and someone holds steel (dl >= 1, excluding bite)
    if not fight.get("drew_first"):
        for cid in list(fight.get("a", [])) + list(fight.get("b", [])):
            f = fight["fighters"].get(cid)
            if f and _is_steel(f.get("weapon", "fists")):
                fight["drew_first"] = cid
                break

    # Step 1: Pick moves and targets for every active fighter
    moves: dict[str, str] = {}
    rngs: dict[str, random.Random] = {}
    targets: dict[str, str] = {}
    flee_dest: dict[str, str | None] = {}
    _flee_mode_val: str | None = None
    exits_barred = _exits_barred(conn, room_id, now_min) if (conn is not None and room_id) else False
    if conn is not None:
        fight["_exits_barred"] = exits_barred

    ordered_cids = [
        cid for cid in (list(fight.get("a", [])) + list(fight.get("b", [])))
        if cid in fight["fighters"]
    ]
    for cid in ordered_cids:
        f = fight["fighters"][cid]
        if not _is_active(f):
            continue
        foes = _active_foes(fight, f["side"])
        if not foes and not _feed_targets(fight, f):
            continue

        if f.get("is_player"):
            rng = _rng(fight["fight_id"], n, cid)
            rngs[cid] = rng
            if force_player_flee:
                f["down"] = False
                f["held_by"] = ""
                mv = "flee"
            elif n == 1 and _is_surprised(f, fight):
                mv = "surprised"
            elif player_move == "yield":
                mv = "yield"
            elif f.get("held_by"):
                mv = "shout" if player_move == "shout" else "struggle"
            elif f.get("down"):
                mv = "shout" if player_move == "shout" else "rise"
            else:
                mv = player_move if player_move in ("strike", "guard", "restrain", "flee", "yield", "taunt", "shout", "feed") else "strike"
            moves[cid] = mv
        else:
            mv, rng = _npc_pick_move(f, foes, fight, n, can_flee=(not exits_barred), exits_barred=exits_barred)
            moves[cid] = mv
            rngs[cid] = rng

        # Check Flee room availability immediately so barred flee becomes Guard
        if moves[cid] == "flee":
            if not force_player_flee and (f.get("down") or f.get("held_by")):
                moves[cid] = "struggle" if f.get("held_by") else "rise"
            elif conn is not None and room_id and not force_player_flee:
                if _flee_mode_val is None:
                    _flee_mode_val = _flee_mode(conn, room_id)
                if _flee_mode_val == "open":
                    flee_dest[cid] = ""
                else:
                    adj = None
                    if _flee_mode_val != "barred" and not exits_barred:
                        from db import affect, door_locks as _dl_f
                        adj = affect._adjacent_room(conn, room_id, cid=cid, now_min=int(now_min), locations=locations)
                        if adj and _dl_f.is_door_barred(conn, room_id, adj, int(now_min)):
                            from db import sneak_state as _ss_f
                            adj = next((o for o in _ss_f._adjacent_rooms(conn, room_id)
                                        if not _dl_f.is_door_barred(conn, room_id, o, int(now_min))), None)
                    if adj is None:
                        moves[cid] = "guard"
                        txt = ("The door is barred — there is no way out." if (_flee_mode_val == "doors" and exits_barred)
                               else f"{_nm(f)} {_vb(f, 'tries', 'try')} to flee, but the way is barred.")
                        lines.append(_line(n, cid, "flee", txt, band="fail", down=bool(f.get("down"))))
                        print(f"[fight] ex {n}: {txt}")
                    else:
                        flee_dest[cid] = adj
            else:
                flee_dest[cid] = ""

        if moves[cid] in ("strike", "restrain"):
            tgt = _pick_target(f, foes, fight, rngs[cid])
            if tgt:
                targets[cid] = tgt["cid"]
        elif moves[cid] == "feed":
            ftgts = _feed_targets(fight, f)
            chosen = fight.get("player_target") or "" if f.get("is_player") else ""
            tgt = next((x for x in ftgts if chosen and x["cid"] == chosen), ftgts[0] if ftgts else None)
            if tgt:
                targets[cid] = tgt["cid"]

    # Step 2: Handle fighters who chose "yield" at the start of the exchange
    has_active_player = any(f.get("is_player") and _is_standing_and_willing(f) for f in fight["fighters"].values())
    for cid in ordered_cids:
        if moves.get(cid) != "yield" or not _is_active(fight["fighters"][cid]):
            continue
        f = fight["fighters"][cid]
        f["yielded"], f["held_by"] = True, ""
        txt = f"{_nm(f)} {_vb(f, 'yields', 'yield')}."
        lines.append(_line(n, cid, "yield", txt, down=bool(f.get("down"))))
        if conn is not None:
            print(f"[fight] ex {n}: {txt}")

        foes = _active_foes(fight, f["side"])
        if any(foe.get("is_player") for foe in foes) and not f.get("is_player"):
            fight["awaiting_yield"] = True
        else:
            for foe in foes:
                if foe.get("is_player"):
                    continue
                if _npc_spares_yielder(foe):
                    f["spared"] = True
                    s_txt = f"{_nm(foe)} {_vb(foe, 'spares', 'spare')} {_obj(f)}."
                    lines.append(_line(n, foe["cid"], "spare", s_txt, target=cid, down=bool(f.get("down"))))
                    if conn is not None:
                        print(f"[fight] ex {n}: {s_txt}")
                else:
                    foe_rng = _rng(fight["fight_id"], n, foe["cid"] + ":fin")
                    lines.append(_resolve_strike(
                        conn, fight, n, foe, f, foe_rng, def_move="yield", finish_blow=True,
                        now_min=now_min, locations=locations, events_out=events_out))

    if fight.get("awaiting_yield"):
        fight["log"].extend(lines)
        return lines

    # Check if yielding already ended the fight
    if _check_fight_end(fight):
        fight["log"].extend(lines)
        return lines

    # Step 2b: the player's Taunt (B8). It spends his exchange (he neither
    # strikes nor guards). AFTER the start-of-exchange yields (Argon diff
    # review): a foe who yields now is never taunted. The goad is rolled from
    # HIS rng stream only, so every die the foe throws is what it would have
    # been without the taunt.
    for cid in ordered_cids:
        if moves.get(cid) != "taunt":
            continue
        pf = fight["fighters"][cid]
        foe = _taunt_target(fight, pf)
        if not foe:
            continue
        goaded = False
        p_goad = _goad_chance(foe)
        if p_goad > 0.0:
            goaded = rngs[cid].random() < p_goad
        if goaded:
            # A goad already burning THIS exchange stays lit through it (a
            # repeat taunt extends it, never snuffs it for the rest of n).
            was = _goad_active(fight, foe, n)
            foe["goaded_by"] = cid
            foe["goaded_from"] = n if was else n + 1
            foe["goaded_until"] = n + 2
            txt = f"You taunt {_obj(foe)}. {_obj(foe)} comes at you in a fury."
        else:
            txt = f"You taunt {_obj(foe)}. {_obj(foe)} does not rise to it."
        lines.append({
            "n": n,
            "actor": cid,
            "move": "taunt",
            "target": foe["cid"],
            "band": "win" if goaded else "fail",
            "sev": 0,
            "down": False,
            "dead": False,
            "text": txt,
        })
        if conn is not None:
            print(f"[fight] ex {n}: {txt}")

    # Step 3: Resolve "struggle" (reversed Restrain contest for already-held fighters)
    for cid in ordered_cids:
        if moves.get(cid) != "struggle":
            continue
        f = fight["fighters"][cid]
        if not _is_active(f) or not f.get("held_by"):
            continue
        holder_cid = f["held_by"]
        holder = fight["fighters"].get(holder_cid)
        if not holder or not _is_standing_and_willing(holder):
            f["held_by"] = ""
            continue
        rng = rngs[cid]
        helpers = sum(
            1 for ocid, tgt_id in targets.items()
            if ocid != holder_cid
            and fight["fighters"][ocid]["side"] == holder["side"]
            and tgt_id == cid
            and _is_standing_and_willing(fight["fighters"][ocid])
        )
        s_roll = rng.randint(1, 20) + (int(f.get("martial", 0)) // 2) + (
            3 if "Strong" in (f.get("traits") or []) else 0
        )
        h_roll = rng.randint(1, 20) + (int(holder.get("martial", 0)) // 2) + (
            3 if "Strong" in (holder.get("traits") or []) else 0
        ) + 2 * helpers
        if s_roll >= h_roll:
            f["held_by"] = ""
            txt = f"{_nm(f)} {_vb(f, 'wrenches', 'wrench')} free of {_obj(holder)}."
            band = "win"
        else:
            txt = f"{_nm(f)} {_vb(f, 'struggles', 'struggle')} against {_obj(holder)} but {_vb(f, 'is', 'are')} held fast."
            band = "fail"
        lines.append({
            "n": n,
            "actor": cid,
            "move": "struggle",
            "target": holder_cid,
            "band": band,
            "sev": 0,
            "down": bool(f.get("down")),
            "dead": False,
            "text": txt,
        })
        if conn is not None:
            print(f"[fight] ex {n}: {txt}")

    # Step 4: Resolve "restrain" contests (before Flee and Strike)
    # Track failed restrains: {(defender_cid, restrainer_cid)} for +2 strike bonus
    failed_restrains: set[tuple[str, str]] = set()
    for cid in ordered_cids:
        if moves.get(cid) != "restrain":
            continue
        att_f = fight["fighters"][cid]
        if not _is_standing_and_willing(att_f):
            continue
        tgt_cid = targets.get(cid)
        def_f = fight["fighters"].get(tgt_cid) if tgt_cid else None
        if not def_f or not _is_active(def_f):
            continue
        rng = rngs[cid]
        helpers = sum(
            1 for ocid, otgt in targets.items()
            if ocid != cid
            and fight["fighters"][ocid]["side"] == att_f["side"]
            and otgt == tgt_cid
            and moves.get(ocid) in ("restrain", "strike")
            and _is_standing_and_willing(fight["fighters"][ocid])
        )
        att_dl = _weapon_info(att_f.get("weapon", "fists"))["dl"]
        def_dl = _weapon_info(def_f.get("weapon", "fists"))["dl"]
        att_roll = (
            rng.randint(1, 20)
            + (int(att_f.get("martial", 0)) // 2)
            + (3 if "Strong" in (att_f.get("traits") or []) else 0)
            + 2 * helpers
        )
        def_roll = (
            rng.randint(1, 20)
            + (int(def_f.get("martial", 0)) // 2)
            + (3 if "Strong" in (def_f.get("traits") or []) else 0)
            + (2 if moves.get(tgt_cid) == "guard" else 0)
            - (2 if att_dl == 0 and def_dl >= 1 else 0)
        )
        if att_roll >= def_roll:
            def_f["held_by"] = cid
            txt = f"{_nm(att_f)} {_vb(att_f, 'seizes', 'seize')} and {_vb(att_f, 'restrains', 'restrain')} {_obj(def_f)}."
            band = "win"
        else:
            failed_restrains.add((tgt_cid, cid))
            txt = f"{_nm(att_f)} {_vb(att_f, 'tries', 'try')} to restrain {_obj(def_f)} and {_vb(att_f, 'fails', 'fail')}."
            band = "fail"
        lines.append({
            "n": n,
            "actor": cid,
            "move": "restrain",
            "target": tgt_cid,
            "band": band,
            "sev": 0,
            "down": bool(def_f.get("down")),
            "dead": False,
            "text": txt,
        })
        if conn is not None:
            print(f"[fight] ex {n}: {txt}")

    # Step 4b: Symmetric `shout` for help (blocked if restrained — including this exchange)
    for cid in ordered_cids:
        if moves.get(cid) != "shout" or not _is_active(fight["fighters"][cid]):
            continue
        sf = fight["fighters"][cid]
        if sf.get("held_by"):
            txt = f"{_nm(sf)} {_vb(sf, 'tries', 'try')} to cry out, choked by the grip."
            lines.append(_line(n, cid, "shout", txt, band="fail", down=bool(sf.get("down"))))
        else:
            sf["shouted"] = True
            sres = {}
            if conn is not None:
                try:
                    from db import fight_law as _fl_s
                    sres = _fl_s.answer_shout(conn, fight, sf, int(now_min), locations=locations) or {}
                except Exception as exc:
                    print(f"[fight] answer_shout skipped: {exc}")
            cry = f"{_nm(sf)} {_vb(sf, 'cries', 'cry')} out for help!"
            txt = f"{cry} {sres['text']}" if sres.get("text") else cry
            band = "win" if (sres.get("joining") or sres.get("battering") or sres.get("hue")) else "fail"
            lines.append(_line(n, cid, "shout", txt, band=band, down=bool(sf.get("down"))))
        if conn is not None:
            print(f"[fight] ex {n}: {txt}")

    # Step 5: Resolve Flee (and parting strikes against fleers first)
    parting_struck: set[str] = set()
    for cid in ordered_cids:
        if moves.get(cid) != "flee":
            continue
        fleer = fight["fighters"][cid]
        if not _is_active(fleer):
            continue
        if fleer.get("held_by"):
            # Restrained this exchange -> cannot flee
            continue
        # Any foe who chose Strike at the fleer (or any active foe when force_player_flee)
        # strikes first at -2 (+2 instead if fleer's protection >= 4)
        for ocid in ordered_cids:
            foe = fight["fighters"][ocid]
            if foe["side"] == fleer["side"] or not _is_standing_and_willing(foe):
                continue
            if moves.get(ocid) == "strike" and (targets.get(ocid) == cid or force_player_flee):
                if not _is_active(fleer):
                    break
                flee_mod = 2 if int(fleer.get("prot", 0)) >= 4 else -2
                same_target_count = sum(
                    1 for xcid, xtgt in targets.items()
                    if fight["fighters"][xcid]["side"] == foe["side"]
                    and xtgt == cid
                    and moves.get(xcid) in ("strike", "restrain")
                    and _is_standing_and_willing(fight["fighters"][xcid])
                )
                gang_bon = min(4, 2 * max(0, same_target_count - 1))
                ln = _resolve_strike(
                    conn,
                    fight,
                    n,
                    foe,
                    fleer,
                    rngs[ocid],
                    def_move="flee",
                    ganging_bonus=gang_bon,
                    extra_att_mod=flee_mod,
                    now_min=now_min,
                    locations=locations,
                    events_out=events_out,
                )
                lines.append(ln)
                parting_struck.add(ocid)

        if not fleer.get("dead") and not fleer.get("out") and not fleer.get("held_by"):
            fleer["fled"] = True
            dest = flee_dest.get(cid) or ""
            if conn is not None and dest and not force_player_flee:
                try:
                    import move_engine
                    if fleer.get("is_player"):
                        move_engine.place_player(dest, reason="flee")
                        if isinstance(locations, dict):
                            locations[cid] = dest
                    else:
                        move_engine.set_npc_live(cid, dest)
                        if isinstance(locations, dict):
                            locations[cid] = dest
                except Exception as exc:
                    if isinstance(locations, dict):
                        locations[cid] = dest
                    print(f"[fight] move on flee skipped for {cid}: {exc}")
            txt = f"{_nm(fleer)} {_vb(fleer, 'flees', 'flee')} the fight."
            lines.append({
                "n": n,
                "actor": cid,
                "move": "flee",
                "target": dest,
                "band": "win",
                "sev": 0,
                "down": bool(fleer.get("down")),
                "dead": False,
                "text": txt,
            })
            if conn is not None:
                print(f"[fight] ex {n}: {txt}")

    # Step 6: Log Guard moves
    for cid in ordered_cids:
        if moves.get(cid) == "guard":
            f = fight["fighters"][cid]
            if _is_standing_and_willing(f):
                txt = f"{_nm(f)} {_vb(f, 'stands', 'stand')} on guard."
                lines.append({
                    "n": n,
                    "actor": cid,
                    "move": "guard",
                    "target": "",
                    "band": "",
                    "sev": 0,
                    "down": bool(f.get("down")),
                    "dead": False,
                    "text": txt,
                })
                if conn is not None:
                    print(f"[fight] ex {n}: {txt}")

    # Step 6b: Vampire `feed` finishers (after Struggle so a broken hold foils the feed)
    for cid in ordered_cids:
        if moves.get(cid) == "feed" and _is_standing_and_willing(fight["fighters"][cid]):
            att_f, def_f = fight["fighters"][cid], fight["fighters"].get(targets.get(cid, ""))
            if def_f:
                fk = feed_kind if att_f.get("is_player") else ("kill" if att_f.get("aim") == "kill" else "drain")
                lines.append(_resolve_feed(conn, fight, n, att_f, def_f, fk,
                                           now_min=now_min, locations=locations, events_out=events_out))

    # Step 7: Resolve remaining Strikes simultaneously
    # Snapshot who can strike before simultaneous blows land so both fighters in an
    # exchange swing together (unless already resolved as a parting strike).
    strikers = [
        cid for cid in ordered_cids
        if moves.get(cid) == "strike"
        and cid not in parting_struck
        and _is_standing_and_willing(fight["fighters"][cid])
    ]
    newly_downed: set[str] = set()
    wounded_this_ex: set[str] = set()

    for cid in strikers:
        att_f = fight["fighters"][cid]
        if att_f.get("dead"):
            continue
        tgt_cid = targets.get(cid)
        def_f = fight["fighters"].get(tgt_cid) if tgt_cid else None
        if not def_f or def_f.get("dead") or def_f.get("fled") or def_f.get("spared"):
            foes = _active_foes(fight, att_f["side"])
            def_f = _pick_target(att_f, foes, fight, rngs[cid])
            if not def_f:
                continue
            tgt_cid = def_f["cid"]

        same_target_count = sum(
            1 for xcid, xtgt in targets.items()
            if fight["fighters"][xcid]["side"] == att_f["side"]
            and xtgt == tgt_cid
            and (xcid in strikers or moves.get(xcid) == "restrain")
        )
        gang_bon = min(4, 2 * max(0, same_target_count - 1))
        restrain_fail_bon = 2 if (cid, tgt_cid) in failed_restrains else 0
        shout_bon = 2 if moves.get(tgt_cid) == "shout" else 0
        was_down_before = bool(def_f.get("down"))
        prev_sev_taken = int(def_f.get("sev_taken", 0))

        ln = _resolve_strike(
            conn,
            fight,
            n,
            att_f,
            def_f,
            rngs[cid],
            def_move=moves.get(tgt_cid, ""),
            ganging_bonus=gang_bon,
            extra_att_mod=restrain_fail_bon + shout_bon,
            now_min=now_min,
            locations=locations,
            events_out=events_out,
        )
        lines.append(ln)
        if not was_down_before and def_f.get("down"):
            newly_downed.add(tgt_cid)
        if int(def_f.get("sev_taken", 0)) > prev_sev_taken:
            wounded_this_ex.add(tgt_cid)

    # Step 8: Complete "rise" for fighters who spent this exchange rising
    for cid in ordered_cids:
        if moves.get(cid) == "rise":
            f = fight["fighters"][cid]
            if _is_active(f) and cid not in newly_downed:
                f["down"] = False
                txt = f"{_nm(f)} {_vb(f, f'rises to {_poss(f)}', 'rise to your')} feet."
                lines.append({
                    "n": n,
                    "actor": cid,
                    "move": "rise",
                    "target": "",
                    "band": "",
                    "sev": 0,
                    "down": False,
                    "dead": False,
                    "text": txt,
                })
                if conn is not None:
                    print(f"[fight] ex {n}: {txt}")

    # Step 9: Post-blow morale check for newly wounded NPCs when facing the player
    # (or on the final exchange) so a gravely hurt NPC yields immediately and
    # gives the player the spare/finish prompt.
    if not _check_fight_end(fight):
        has_active_player = any(
            pf.get("is_player") and _is_standing_and_willing(pf)
            for pf in fight["fighters"].values()
        )
        for cid in ordered_cids:
            if cid not in wounded_this_ex:
                continue
            f = fight["fighters"][cid]
            if f.get("is_player") or not _is_active(f):
                continue
            if has_active_player or n >= MAX_EXCHANGES:
                can_flee = (not f.get("down")) and (not f.get("held_by")) and (n < MAX_EXCHANGES)
                m_move = _morale_move(f, can_flee=can_flee, fight=fight, n=n)
                if m_move == "yield":
                    f["yielded"] = True
                    f["held_by"] = ""
                    txt = f"{_nm(f)} {_vb(f, 'cries', 'cry')} quarter and {_vb(f, 'yields', 'yield')}!"
                    lines.append({
                        "n": n,
                        "actor": cid,
                        "move": "yield",
                        "target": "",
                        "band": "",
                        "sev": 0,
                        "down": bool(f.get("down")),
                        "dead": False,
                        "text": txt,
                    })
                    if conn is not None:
                        print(f"[fight] ex {n}: {txt}")
                    foes = _active_foes(fight, f["side"])
                    if any(foe.get("is_player") for foe in foes):
                        fight["awaiting_yield"] = True
                    else:
                        for foe in foes:
                            if _npc_spares_yielder(foe):
                                f["spared"] = True
                            else:
                                foe_rng = _rng(fight["fight_id"], n, foe["cid"] + ":fin")
                                ln = _resolve_strike(
                                    conn,
                                    fight,
                                    n,
                                    foe,
                                    f,
                                    foe_rng,
                                    def_move="yield",
                                    finish_blow=True,
                                    now_min=now_min,
                                    locations=locations,
                                    events_out=events_out,
                                )
                                lines.append(ln)

    fight["log"].extend(lines)
    if not fight.get("awaiting_yield"):
        _check_fight_end(fight)
    return lines


def _check_fight_end(fight: dict) -> bool:
    """Evaluate whether `fight` has reached an end condition and populate outcome fields."""
    if fight.get("ended"):
        return True
    if fight.get("awaiting_yield"):
        return False

    kind = fight.get("kind") or "brawl"
    n = int(fight.get("exchange", 0))
    fighters = fight["fighters"]
    side_a = [fighters[c] for c in fight.get("a", []) if c in fighters]
    side_b = [fighters[c] for c in fight.get("b", []) if c in fighters]

    if fight.get("parted"):
        fight["ended"] = True
        fight["ended_by"] = "parted"
        fight["winner_side"] = ""
        return True

    # duel_first_blood ends as soon as anyone takes sev >= 2
    if kind == "duel_first_blood":
        a_bloodied = any(int(f.get("sev_taken", 0)) >= 2 for f in side_a)
        b_bloodied = any(int(f.get("sev_taken", 0)) >= 2 for f in side_b)
        if a_bloodied or b_bloodied:
            fight["ended"] = True
            any_dead = any(f.get("dead") for f in fighters.values())
            any_out = any(f.get("out") for f in fighters.values())
            fight["ended_by"] = "dead" if any_dead else ("out" if any_out else "yield")
            if b_bloodied and not a_bloodied:
                fight["winner_side"] = "a"
            elif a_bloodied and not b_bloodied:
                fight["winner_side"] = "b"
            else:
                fight["winner_side"] = ""
            return True

    a_standing = [f for f in side_a if _is_standing_and_willing(f)]
    b_standing = [f for f in side_b if _is_standing_and_willing(f)]

    if not a_standing or not b_standing:
        winners = a_standing or b_standing
        losers_chk = side_b if (a_standing and not b_standing) else (side_a if (b_standing and not a_standing) else [])
        meta = fight.get("meta") or {}
        _held_open = any(f.get("held_by") and _is_active(f) for f in losers_chk)
        _out_open = any(f.get("out") and not f.get("dead") and not f.get("yield_resolved")
                        for f in losers_chk)
        if (winners and losers_chk and n < MAX_EXCHANGES and not fight.get("fed")
                and (_held_open or _out_open)
                and any(w.get("is_vampire") and (w.get("is_player") or meta.get("bite_escalation")) for w in winners)):
            if _out_open and not _held_open and any(w.get("is_player") for w in winners):
                fight["awaiting_yield"] = True
            return False
        fight["ended"] = True
        if a_standing and not b_standing:
            fight["winner_side"] = "a"
            losers = side_b
        elif b_standing and not a_standing:
            fight["winner_side"] = "b"
            losers = side_a
        else:
            fight["winner_side"] = ""
            losers = side_a + side_b

        if any(f.get("dead") for f in losers) or any(f.get("dead") for f in fighters.values()):
            fight["ended_by"] = "dead"
        elif any(f.get("out") for f in losers):
            fight["ended_by"] = "out"
        elif any(f.get("held_by") for f in losers):
            fight["ended_by"] = "restrained"
        elif any(f.get("yielded") for f in losers):
            fight["ended_by"] = "yield"
        elif any(f.get("fled") for f in losers):
            fight["ended_by"] = "flee"
        else:
            fight["ended_by"] = "out"
        return True

    if n >= MAX_EXCHANGES:
        fight["ended"] = True
        fight["ended_by"] = "time"
        # On time expiry, if one side took severe damage and the other is untouched,
        # or if both are standing, check if there is a clear victor on points.
        a_max_dealt = max((int(f.get("sev_dealt", 0)) for f in side_a), default=0)
        b_max_dealt = max((int(f.get("sev_dealt", 0)) for f in side_b), default=0)
        if a_max_dealt >= 2 and a_max_dealt > b_max_dealt:
            fight["winner_side"] = "a"
        elif b_max_dealt >= 2 and b_max_dealt > a_max_dealt:
            fight["winner_side"] = "b"
        else:
            fight["winner_side"] = ""
        return True

    return False


def _build_outcome(fight: dict) -> dict:
    """Construct the spec Outcome dict for `fight`."""
    fighters_out = {}
    for cid, f in fight["fighters"].items():
        fighters_out[cid] = {
            "side": f["side"],
            "sev_dealt": int(f.get("sev_dealt", 0)),
            "sev_taken": int(f.get("sev_taken", 0)),
            "dead": bool(f.get("dead", False)),
            "out": bool(f.get("out", False)),
            "fled": bool(f.get("fled", False)),
            "yielded": bool(f.get("yielded", False)),
            "spared": bool(f.get("spared", False)),
            "restrained": bool(f.get("held_by")),
            "weapon": str(f.get("weapon") or "fists"),
            "struck_yielding": bool(f.get("struck_yielding", False)),
            "eldest_kin": str(f.get("eldest_kin") or ""),
        }
    return {
        "fight_id": str(fight.get("fight_id") or ""),
        "kind": str(fight.get("kind") or "brawl"),
        "room_id": str(fight.get("room_id") or ""),
        "case_id": str(fight.get("case_id") or ""),
        "ended_by": str(fight.get("ended_by") or "time"),
        "winner_side": str(fight.get("winner_side") or ""),
        "drew_first": str(fight.get("drew_first") or ""),
        "fighters": fighters_out,
        "log": list(fight.get("log") or []),
        "meta": dict(fight.get("meta") or {}),
    }


def _public_state(fight: dict, conn=None) -> dict:
    """Build the public state dict for HUD / client / exchange responses."""
    awaiting = bool(fight.get("awaiting_yield"))
    player_f = next((f for f in fight["fighters"].values() if f.get("is_player")), None)
    exits_barred = (_exits_barred(conn, fight.get("room_id") or "", fight.get("now_min", 0))
                    if (conn is not None and fight.get("room_id")) else bool(fight.get("_exits_barred", False)))
    if fight.get("ended"):
        avail = []
    elif awaiting:
        avail = ["spare", "finish"]
    elif player_f and player_f.get("held_by"):
        avail = ["restrain", "yield"]
    elif player_f and player_f.get("down"):
        avail = ["strike", "guard", "yield"]
    else:
        avail = ["strike", "guard", "taunt", "restrain", "flee", "yield"]
        if player_f and int(fight.get("exchange", 0)) == 0 and _is_surprised(player_f, fight):
            avail.remove("taunt")
    if exits_barred and "flee" in avail:
        avail.remove("flee")
    can_shout = bool(player_f and not fight.get("ended") and not awaiting and _is_active(player_f) and not player_f.get("held_by"))
    ftgts = _feed_targets(fight, player_f) if (player_f and not fight.get("ended")) else []
    if ftgts and conn is not None:
        try:
            from db import vampire as _vamp
            if not _vamp.is_vampire_cid(conn, player_f["cid"]):
                ftgts = []
        except Exception:
            pass
    feed_targets = [f["cid"] for f in ftgts]
    can_feed = bool(feed_targets)
    avail += (["shout"] if can_shout else []) + (["feed"] if can_feed else [])
    taunt_at = ""
    if "taunt" in avail:
        tf = _taunt_target(fight, player_f)
        taunt_at = tf["cid"] if tf else ""
        if not tf:
            avail.remove("taunt")
    batterers = [{"cid": str(b["cid"]), "name": str(b.get("name") or ""), "from_room": str(b.get("from_room") or ""),
                  "progress": int(b.get("progress", 0)), "side": str(b.get("side") or "")}
                 for b in (fight.get("door_batterers") or []) if isinstance(b, dict) and b.get("cid")]

    return {
        "fight_id": fight.get("fight_id", ""),
        "kind": fight.get("kind", "brawl"),
        "room_id": fight.get("room_id", ""),
        "case_id": fight.get("case_id", ""),
        "exchange": int(fight.get("exchange", 0)),
        "surprise": fight.get("surprise", ""),
        "drew_first": fight.get("drew_first", ""),
        "meta": dict(fight.get("meta") or {}),
        "awaiting_yield": awaiting,
        "available_moves": avail,
        "taunt_at": taunt_at,
        "exits_barred": bool(exits_barred),
        "can_shout": bool(can_shout),
        "can_feed": bool(can_feed),
        "feed_targets": feed_targets,
        "door_batterers": batterers,
        "door_batterers_count": len(batterers),
        "a": list(fight.get("a", [])),
        "b": list(fight.get("b", [])),
        "fighters": copy.deepcopy(fight.get("fighters", {})),
        "ended": bool(fight.get("ended", False)),
        "ended_by": fight.get("ended_by", ""),
        "winner_side": fight.get("winner_side", ""),
        "log": list(fight.get("log") or []),
    }


# ---------------------------------------------------------------------------
# Public API: start, exchange, quick, current, abandon, fight_pins, simulate
# ---------------------------------------------------------------------------

def current(conn) -> dict | None:
    """Return the player's active fight dict parsed from GameState.fight_state, or None."""
    if conn is None:
        return None
    configure(conn)
    try:
        row = _one(conn, "MATCH (g:GameState) RETURN coalesce(g.fight_state, '')")
        raw = row[0] if row else ""
        if not raw or not str(raw).strip():
            return None
        parsed = json.loads(raw)
        if isinstance(parsed, dict) and parsed.get("fight_id"):
            return parsed
    except Exception:
        pass
    return None


def fight_pins(conn) -> dict[str, str]:
    """Return {cid: room_id} for every NPC in the player's live fight."""
    st = current(conn)
    if not st or st.get("ended"):
        return {}
    room_id = st.get("room_id") or ""
    if not room_id:
        return {}
    pins: dict[str, str] = {}
    for cid, f in (st.get("fighters") or {}).items():
        if not isinstance(f, dict):
            continue
        if f.get("is_player") or f.get("dead") or f.get("fled"):
            continue
        pins[cid] = room_id
    return pins


def start(
    conn,
    a: list[str],
    b: list[str],
    *,
    kind: str,
    room_id: str,
    now_min: int,
    aims: dict[str, str],
    weapons: dict[str, str] | None = None,
    surprise: str = "",
    case_id: str = "",
    locations=None,
    events_out: list | None = None,
    meta: dict | None = None,
) -> dict:
    """Start a fight between side `a` and side `b`.

    When the player is among the fighters, the fight is ALWAYS interactive
    (stored in GameState.fight_state, one exchange per player move); otherwise
    it runs to completion at once via `quick`.
    """
    configure(conn)
    if events_out is None:
        events_out = []
    if not a or not b or (set(a) & set(b)):
        return {"ok": False, "reason": "invalid fighters"}
    if kind not in VALID_KINDS:
        return {"ok": False, "reason": f"unknown fight kind {kind!r}"}

    # Refuse while GameState.succession is pending or a fight_state is already active
    g_row = _one(
        conn,
        "MATCH (g:GameState) RETURN coalesce(g.fight_state, ''), coalesce(g.succession, '')",
    )
    if g_row:
        cur_fs, cur_succ = str(g_row[0] or "").strip(), str(g_row[1] or "").strip()
        if cur_succ:
            print("[fight] start refused: succession is pending")
            return {"ok": False, "reason": "succession is pending"}
        if cur_fs:
            print("[fight] start refused: a fight is already in progress")
            return {"ok": False, "reason": "already in a fight"}

    weapons = weapons or {}
    aims = aims or {}
    fighters: dict[str, dict] = {}

    for side_key, side_cids in (("a", a), ("b", b)):
        for cid in side_cids:
            f = _load_fighter(
                conn,
                cid,
                side_key,
                kind=kind,
                aim=aims.get(cid) or _default_aim(kind),
                weapon_override=weapons.get(cid),
                now_min=int(now_min),
            )
            if f is None or f.get("dead"):
                print(f"[fight] start refused: {cid} is dead or missing")
                return {"ok": False, "reason": "target is dead"}
            if int(f.get("age", 30)) < 12:
                print(f"[fight] start refused: {cid} is a child under 12 (age {f.get('age')})")
                return {"ok": False, "reason": "cannot fight a child under twelve"}
            if f.get("out") or f.get("held_by"):
                print(f"[fight] start refused: {cid} is already out or restrained")
                return {"ok": False, "reason": "target is already out or restrained"}
            if not _in_room(conn, cid, room_id, locations=locations):
                print(f"[fight] start refused: {cid} is not in room {room_id}")
                return {"ok": False, "reason": "target is not in the room"}
            fighters[cid] = f

    try:
        from db import infant_care as _ic_ft
        for _fc in sorted(fighters):
            if _ic_ft.carried_by(conn, _fc):
                _ic_ft.settle_carried(conn, _fc, reason="fight", locations=locations, room_id=room_id)
    except Exception as _f_icx:
        print(f"[fight] infant settle skipped: {_f_icx}")

    has_player = any(f.get("is_player") for f in fighters.values())
    if not has_player:
        return quick(
            conn,
            a,
            b,
            kind=kind,
            room_id=room_id,
            now_min=now_min,
            aims=aims,
            weapons=weapons,
            surprise=surprise,
            case_id=case_id,
            locations=locations,
            events_out=events_out,
            meta=meta,
        )

    fight_id = f"fight_{int(now_min)}_{a[0]}_{b[0]}"
    drew_first = ""
    for cid in list(a) + list(b):
        f = fighters[cid]
        if _is_steel(f.get("weapon", "fists")):
            drew_first = cid
            break

    fight = {
        "fight_id": fight_id,
        "kind": kind,
        "room_id": room_id or "",
        "case_id": str(case_id or ""),
        "now_min": int(now_min),
        "exchange": 0,
        "surprise": surprise or "",
        "drew_first": drew_first,
        "awaiting_yield": False,
        "a": list(a),
        "b": list(b),
        "fighters": fighters,
        "ended": False,
        "ended_by": "",
        "winner_side": "",
        "player_died": False,
        "log": [],
        "meta": dict(meta or {}),
        "door_batterers": [],
        "pending_joiners": [],
    }
    _notify_reset("start")
    _save_fight_state(conn, fight)
    print(f"[fight] interactive fight started: {fight_id} ({kind}) in {room_id}: {a} vs {b}")
    return {
        "ok": True,
        "interactive": True,
        "fight_id": fight_id,
        "kind": kind,
        "room_id": room_id or "",
        "state": _public_state(fight, conn=conn),
        "ended": False,
        "outcome": None,
        "player_died": False,
    }


def exchange(
    conn,
    player_move: str,
    now_min: int,
    events_out: list | None = None,
    locations=None,
    target: str | None = None,
    feed_kind: str | None = None,
) -> dict:
    """Resolve one exchange of the player's interactive fight. `target` names
    the foe his Strike / Restrain / Feed is aimed at (else the NPC target rule)."""
    configure(conn)
    if events_out is None:
        events_out = []
    fight = current(conn)
    if not fight:
        return {"ok": False, "reason": "no active fight"}

    move = str(player_move or "").strip().lower()
    if move not in VALID_PLAYER_MOVES:
        return {"ok": False, "reason": f"invalid move {player_move!r}"}
    fkind = "kill" if (move == "feed_kill" or str(feed_kind or "").strip().lower() == "kill") else "drain"
    if move in ("feed_drain", "feed_kill"):
        move = "feed"
    if fight.get("awaiting_yield") and move not in ("spare", "finish", "feed"):
        return {"ok": False, "reason": "spare or finish"}
    if not fight.get("awaiting_yield") and move in ("spare", "finish"):
        return {"ok": False, "reason": "no foe has yielded"}
    if move == "feed":
        pf_chk = next((f for f in fight["fighters"].values() if f.get("is_player")), None)
        if not pf_chk or not _feed_targets(fight, pf_chk):
            return {"ok": False, "reason": "cannot feed right now"}

    fight["now_min"] = int(now_min)
    fight["player_target"] = str(target or "")
    lines = _run_exchange(
        conn,
        fight,
        player_move=move,
        now_min=int(now_min),
        locations=locations,
        events_out=events_out,
        feed_kind=fkind,
    )

    player_f = next((f for f in fight["fighters"].values() if f.get("is_player")), None)
    player_inactive = bool(
        fight.get("player_died")
        or (
            player_f is not None
            and (
                player_f.get("dead")
                or player_f.get("fled")
                or player_f.get("out")
                or player_f.get("yielded")
                or player_f.get("spared")
            )
        )
    )
    if player_inactive and not fight.get("ended"):
        fight["awaiting_yield"] = False
        while not fight.get("ended") and int(fight.get("exchange", 0)) < MAX_EXCHANGES:
            more = _run_exchange(
                conn,
                fight,
                player_move=None,
                now_min=int(now_min),
                locations=locations,
                events_out=events_out,
            )
            lines.extend(more)
        if not fight.get("ended"):
            _check_fight_end(fight)

    ended = bool(fight.get("ended") or player_inactive)
    if ended and not fight.get("ended"):
        fight["ended"] = True
        if not fight.get("ended_by"):
            fight["ended_by"] = (
                "dead"
                if (fight.get("player_died") or (player_f and player_f.get("dead")))
                else (
                    "flee"
                    if (player_f and player_f.get("fled"))
                    else (
                        "yield"
                        if (player_f and (player_f.get("yielded") or player_f.get("spared")))
                        else "out"
                    )
                )
            )
    player_died = bool(fight.get("player_died"))
    outcome = None

    if ended:
        _clear_fight_state(conn)
        outcome = _build_outcome(fight)
        _fdids = _record_fight_law(conn, outcome, int(now_min), events_out, locations=locations)
        _ground_fight_aftermath(conn, outcome, int(now_min), locations=locations, deed_ids=_fdids)
        _notify_end(conn, outcome, now_min, events_out, locations)
        print(
            f"[fight] interactive fight ended: {fight['fight_id']} "
            f"by {outcome['ended_by']} (winner={outcome['winner_side']!r})"
        )
    elif not player_died:
        _save_fight_state(conn, fight)

    return {
        "ok": True,
        "exchange": int(fight.get("exchange", 0)),
        "lines": lines,
        "state": _public_state(fight, conn=conn),
        "ended": ended,
        "outcome": outcome,
        "player_died": player_died,
    }


def abandon(conn, now_min: int, events_out: list | None = None, locations=None) -> dict:
    """Abandon the player's active fight (Flee for him; parting blows resolve)."""
    configure(conn)
    if events_out is None:
        events_out = []
    fight = current(conn)
    if not fight:
        return {"ok": False, "reason": "no active fight"}

    fight["awaiting_yield"] = False
    _notify_reset("abandon")
    lines = _run_exchange(
        conn,
        fight,
        player_move="flee",
        now_min=int(now_min),
        locations=locations,
        events_out=events_out,
        force_player_flee=True,
    )
    if not fight.get("ended"):
        fight["ended"] = True
        player_f = next((f for f in fight["fighters"].values() if f.get("is_player")), None)
        p_side = player_f["side"] if player_f else "a"
        fight["ended_by"] = "dead" if fight.get("player_died") else "flee"
        fight["winner_side"] = "b" if p_side == "a" else "a"

    _clear_fight_state(conn)
    outcome = _build_outcome(fight)
    _fdids = _record_fight_law(conn, outcome, int(now_min), events_out, locations=locations)
    _ground_fight_aftermath(conn, outcome, int(now_min), locations=locations, deed_ids=_fdids)
    _notify_end(conn, outcome, now_min, events_out, locations)
    print(f"[fight] fight abandoned by player: {fight['fight_id']} -> {outcome['ended_by']}")
    return {
        "ok": True,
        "exchange": int(fight.get("exchange", 0)),
        "lines": lines,
        "state": _public_state(fight, conn=conn),
        "ended": True,
        "outcome": outcome,
        "player_died": bool(fight.get("player_died")),
    }


def quick(
    conn,
    a: list[str],
    b: list[str],
    *,
    kind: str,
    room_id: str,
    now_min: int,
    aims: dict[str, str],
    weapons: dict[str, str] | None = None,
    surprise: str = "",
    case_id: str = "",
    locations=None,
    events_out: list | None = None,
    meta: dict | None = None,
) -> dict:
    """Run an NPC fight to completion at once and return the Outcome dict."""
    configure(conn)
    if events_out is None:
        events_out = []
    if not a or not b or (set(a) & set(b)):
        return {"ok": False, "reason": "invalid fighters"}
    weapons = weapons or {}
    aims = aims or {}
    fighters: dict[str, dict] = {}

    for side_key, side_cids in (("a", a), ("b", b)):
        for cid in side_cids:
            f = _load_fighter(
                conn,
                cid,
                side_key,
                kind=kind,
                aim=aims.get(cid) or _default_aim(kind),
                weapon_override=weapons.get(cid),
                now_min=int(now_min),
            )
            if f is None or f.get("dead"):
                return {"ok": False, "reason": "target is dead"}
            if f.get("is_player"):
                return {"ok": False, "reason": "player cannot be in a quick fight"}
            fighters[cid] = f

    fight_id = f"fight_{int(now_min)}_{a[0]}_{b[0]}"
    drew_first = ""
    for cid in list(a) + list(b):
        f = fighters[cid]
        if _is_steel(f.get("weapon", "fists")):
            drew_first = cid
            break

    fight = {
        "fight_id": fight_id,
        "kind": kind,
        "room_id": room_id or "",
        "case_id": str(case_id or ""),
        "now_min": int(now_min),
        "exchange": 0,
        "surprise": surprise or "",
        "drew_first": drew_first,
        "awaiting_yield": False,
        "a": list(a),
        "b": list(b),
        "fighters": fighters,
        "ended": False,
        "ended_by": "",
        "winner_side": "",
        "player_died": False,
        "log": [],
        "meta": dict(meta or {}),
    }

    print(f"[fight] quick fight started: {fight_id} ({kind}) in {room_id}: {a} vs {b}")
    while not fight.get("ended") and int(fight.get("exchange", 0)) < MAX_EXCHANGES:
        _run_exchange(
            conn,
            fight,
            player_move=None,
            now_min=int(now_min),
            locations=locations,
            events_out=events_out,
        )

    if not fight.get("ended"):
        _check_fight_end(fight)

    outcome = _build_outcome(fight)
    _fdids = _record_fight_law(conn, outcome, int(now_min), events_out, locations=locations)
    _ground_fight_aftermath(conn, outcome, int(now_min), locations=locations, deed_ids=_fdids)
    _notify_end(conn, outcome, now_min, events_out, locations)
    print(
        f"[fight] quick fight ended: {fight_id} by {outcome['ended_by']} "
        f"(winner={outcome['winner_side']!r})"
    )
    res = dict(outcome)
    res["ok"] = True
    res["ended"] = True
    res["outcome"] = outcome
    return res


def simulate(
    fa: dict,
    fb: dict,
    kind: str = "brawl",
    n: int = 1,
    seed: str | int = "sim",
) -> dict:
    """DB-free fight simulator using the exact same exchange & dice rules."""
    total = max(1, int(n))
    deaths = 0
    deaths_a = 0
    deaths_b = 0
    wins_a = 0
    wins_b = 0
    ties = 0
    grave_wounds = 0
    serious_wounds = 0
    by_end: dict[str, int] = {}
    last_outcome = None

    for i in range(total):
        f_a = _fighter_from_spec(fa, "a", kind, "a")
        f_b = _fighter_from_spec(fb, "b", kind, "b")
        if f_a["cid"] == f_b["cid"]:
            f_a["cid"] = "a"
            f_b["cid"] = "b"

        fight_id = f"{seed}:{i}"
        drew_first = ""
        for f in (f_a, f_b):
            if _is_steel(f.get("weapon", "fists")):
                drew_first = f["cid"]
                break

        fight = {
            "fight_id": fight_id,
            "kind": kind,
            "room_id": "",
            "now_min": 0,
            "exchange": 0,
            "surprise": str(fa.get("surprise") or fb.get("surprise") or ""),
            "drew_first": drew_first,
            "awaiting_yield": False,
            "a": [f_a["cid"]],
            "b": [f_b["cid"]],
            "fighters": {f_a["cid"]: f_a, f_b["cid"]: f_b},
            "ended": False,
            "ended_by": "",
            "winner_side": "",
            "player_died": False,
            "log": [],
        }

        while not fight.get("ended") and int(fight.get("exchange", 0)) < MAX_EXCHANGES:
            _run_exchange(None, fight, player_move=None, now_min=0)

        if not fight.get("ended"):
            _check_fight_end(fight)

        out = _build_outcome(fight)
        last_outcome = out
        eb = out["ended_by"]
        by_end[eb] = by_end.get(eb, 0) + 1

        fa_out = out["fighters"][f_a["cid"]]
        fb_out = out["fighters"][f_b["cid"]]
        if fa_out["dead"] or fb_out["dead"]:
            deaths += 1
        if fa_out["dead"]:
            deaths_a += 1
        if fb_out["dead"]:
            deaths_b += 1

        if out["winner_side"] == "a":
            wins_a += 1
        elif out["winner_side"] == "b":
            wins_b += 1
        else:
            ties += 1

        max_sev = max(fa_out["sev_taken"], fb_out["sev_taken"])
        if max_sev >= 4 and not (fa_out["dead"] or fb_out["dead"]):
            grave_wounds += 1
        if max_sev >= 3 and not (fa_out["dead"] or fb_out["dead"]):
            serious_wounds += 1

    res = {
        "n": total,
        "kind": kind,
        "deaths": deaths,
        "deaths_a": deaths_a,
        "deaths_b": deaths_b,
        "total_deaths": deaths_a + deaths_b,
        "death_rate": deaths / total,
        "wins_a": wins_a,
        "wins_b": wins_b,
        "a_wins": wins_a,
        "b_wins": wins_b,
        "ties": ties,
        "win_rate_a": wins_a / total,
        "win_rate_b": wins_b / total,
        "grave_wounds": grave_wounds,
        "serious_wounds": serious_wounds,
        "by_end": by_end,
        "last_outcome": last_outcome,
    }
    if total == 1 and last_outcome is not None:
        res.update(last_outcome)
    return res
