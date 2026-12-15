"""Unified condition model for wounds and sickness (Epic B, phase B1a).

Storage lives in the existing `Character.temp_traits` JSON column (read and
written raw — never through `temp_traits_engine.get_active_temp_traits`, which
synthesises Withdrawal and needs cards on read). Each condition is a temp-trait
entry with `trait` in `("Wounded", "Ill")`, `until_min = COND_FOREVER = 10**15`,
and a `cond` dictionary holding the progression state.
"""
import json
import random
from datetime import date as _date_cls

COND_FOREVER = 10**15

KIND_TO_TRAIT = {
    "wound": "Wounded",
    "sickness": "Ill",
    "decline": "Ill",
    "poison": "Ill",
}

NEED_BY_SEV = {1: 2.0, 2: 5.0, 3: 10.0, 4: 18.0}
HP_COST_BY_SEV = {1: 3, 2: 10, 3: 20, 4: 35}
ROLL_PENALTY_BY_SEV = {1: 0, 2: 1, 3: 3, 4: 6}

WOUND_SEV_NAMES = {
    1: "bruised",
    2: "lightly wounded",
    3: "badly wounded",
    4: "gravely wounded",
}
SICK_SEV_NAMES = {
    1: "a chill",
    2: "ailing",
    3: "fevered",
    4: "gravely ill",
}
ONSET_DETAILS = {
    1: "a chill",
    2: "a flux",
    3: "a fever",
    4: "a wasting fever",
}

WORSEN_BASE = {1: 0.0, 2: 0.015, 3: 0.04, 4: 0.08}
BED_BASE_P = {1: 0.2, 2: 0.6, 3: 0.85, 4: 0.97}
BED_MINUS_TRAITS = frozenset({"Diligent", "Ambitious", "Stubborn", "Brave", "Wrathful"})
BED_PLUS_TRAITS = frozenset({"Lazy", "Craven", "Frail"})

ONSET_BASE_P_DAY = 0.0004

try:
    from db.temp_traits_engine import NO_FATALITY_SOURCES
except Exception:
    NO_FATALITY_SOURCES = frozenset({"bite", "forage", "flog"})

POISON_CURE_BASE = 0.01
POISON_CURE_PER_LEARNING = 0.012   # x physician learning skill (0..20) -> +0.00..+0.24
POISON_CURE_PER_DAY_LEFT = 0.035   # x min(5, doom_day - day_ord)      -> +0.035..+0.175
POISON_CURE_MIN_P = 0.05
POISON_CURE_MAX_P = 0.50
POISON_CURE_CAP_DAYS = 5


def poison_cure_prob(learning: int, days_left: int) -> float:
    d_left = int(days_left)
    if d_left <= 0:
        return 0.0
    raw = (
        POISON_CURE_BASE
        + POISON_CURE_PER_LEARNING * int(learning)
        + POISON_CURE_PER_DAY_LEFT * min(POISON_CURE_CAP_DAYS, d_left)
    )
    return max(POISON_CURE_MIN_P, min(POISON_CURE_MAX_P, raw))


def _heal_cap(kind: str, sev: int, hp_lost: int) -> int:
    return max(0, int(hp_lost) - (5 if (kind == "wound" and int(sev) == 4) else 0))


def _get_hp_healed(
    cond: dict, kind: str, sev: int, hp_lost: int, old_prog: float, need: float
) -> int:
    cap = _heal_cap(kind, sev, hp_lost)
    if "hp_healed" in cond and cond["hp_healed"] is not None:
        return max(0, int(cond["hp_healed"]))
    return min(cap, round(cap * min(1.0, max(0.0, float(old_prog)) / float(need))))


_STD_RANDOM_MOD = random
_STD_RANDOM_FN = random.random
_STD_RANDINT_FN = random.randint


def _roll_01(seed: str) -> float:
    if random is not _STD_RANDOM_MOD or getattr(random, "random", None) is not _STD_RANDOM_FN:
        return float(random.random())
    return _STD_RANDOM_MOD.Random(seed).random()


def _roll_int(a: int, b: int, seed: str | None = None) -> int:
    if random is not _STD_RANDOM_MOD or getattr(random, "randint", None) is not _STD_RANDINT_FN:
        return int(random.randint(a, b))
    if seed is not None:
        return int(_STD_RANDOM_MOD.Random(seed).randint(a, b))
    return int(_STD_RANDOM_MOD.randint(a, b))


def configure(conn) -> None:
    if conn is None or conn.__dict__.get("_sov_ddl_conditions"):
        return
    try:
        from db import temp_traits_engine as _tte
        _tte.ensure_temp_traits_schema(conn)
    except Exception:
        pass
    for stmt in (
        "ALTER TABLE Character ADD temp_traits STRING DEFAULT '[]'",
        "ALTER TABLE Character ADD health INT64 DEFAULT 100",
        "ALTER TABLE Character ADD sick_until_day INT64 DEFAULT 0",
        "ALTER TABLE Character ADD sick_fate STRING DEFAULT ''",
        "ALTER TABLE GameState ADD deprivation_pass_day INT64 DEFAULT 0",
    ):
        try:
            conn.execute(stmt)
        except Exception:
            pass
    conn.__dict__["_sov_ddl_conditions"] = True


def _rows(conn, q: str, p: dict | None = None) -> list:
    res = conn.execute(q, p or {})
    out = []
    while res.has_next():
        out.append(res.get_next())
    return out


def _one(conn, q: str, p: dict | None = None):
    r = _rows(conn, q, p)
    return r[0] if r else None


def _parse_raw_traits(raw) -> list[dict]:
    if not raw or raw == "[]":
        return []
    try:
        parsed = json.loads(raw) if isinstance(raw, str) else raw
        if isinstance(parsed, list):
            return [dict(t) for t in parsed if isinstance(t, dict)]
    except Exception:
        pass
    return []


def _day_ord_from_min(conn, now_min: int) -> int:
    if now_min and int(now_min) >= 1440:
        return int(now_min) // 1440
    try:
        row = _one(conn, "MATCH (g:GameState) RETURN g.current_date")
        if row and row[0] and hasattr(row[0], "toordinal"):
            return row[0].toordinal()
    except Exception:
        pass
    return int(now_min or 0) // 1440


def sev_name(entry_or_kind, sev: int | None = None) -> str:
    if isinstance(entry_or_kind, dict):
        cond = entry_or_kind.get("cond")
        if isinstance(cond, dict):
            kind = str(cond.get("kind") or ("wound" if entry_or_kind.get("trait") == "Wounded" else "sickness"))
            s = int(cond.get("sev") or entry_or_kind.get("severity") or 1)
        else:
            kind = "wound" if entry_or_kind.get("trait") == "Wounded" else "sickness"
            s = int(float(entry_or_kind.get("severity") or 1))
    else:
        kind = "wound" if str(entry_or_kind) in ("wound", "Wounded") else "sickness"
        s = int(sev or 1)
    s = max(1, min(4, s))
    if kind == "wound":
        return WOUND_SEV_NAMES[s]
    return SICK_SEV_NAMES[s]


def _upgrade_legacy_in_place(item: dict, now_min: int, *, fists: bool = False) -> bool:
    """Upgrade a legacy 'Wounded' or 'Ill' entry (without 'cond') in place to sev 1.
    Feverish legacy entries are left alone."""
    trait = item.get("trait")
    if trait not in ("Wounded", "Ill") or isinstance(item.get("cond"), dict):
        return False
    kind = "wound" if trait == "Wounded" else "sickness"
    item["until_min"] = COND_FOREVER
    item["severity"] = 1.0
    item["source"] = str(item.get("source") or "legacy")
    item["detail"] = str(item.get("detail") or "")
    item["cond"] = {
        "kind": kind,
        "sev": 1,
        "progress": 0.0,
        "hp_lost": 0,
        "hp_healed": 0,
        "fists": bool(fists),
        "treated_until": 0,
        "abed": False,
        "bed_min": 0,
        "exert_day": 0,
        "by": "",
        "at": int(now_min or 0),
        "doom_day": 0,
        "death_h": 0.0,
    }
    return True


def _mirror_values(items: list[dict], day_ord: int) -> tuple[int, str]:
    sick_until = 0
    sick_fate = ""
    for t in items:
        c = t.get("cond")
        if not isinstance(c, dict):
            continue
        c_kind = str(c.get("kind") or ("wound" if t.get("trait") == "Wounded" else "sickness"))
        c_sev = int(c.get("sev") or 1)
        if bool(c.get("abed")) and (c_kind in ("sickness", "decline", "poison") or c_sev >= 3):
            sick_until = int(day_ord) + 1
        if c_kind == "poison" and int(c.get("doom_day") or 0) > 0:
            sick_fate = "doomed"
    return sick_until, sick_fate


def _write_char_conditions(
    conn,
    cid: str,
    items: list[dict],
    day_ord: int,
    *,
    health: int | None = None,
) -> tuple[int, str]:
    sick_until, sick_fate = _mirror_values(items, day_ord)
    if health is None:
        conn.execute(
            "MATCH (c:Character {id: $cid}) "
            "SET c.temp_traits = $json, c.sick_until_day = $su, c.sick_fate = $sf",
            {"cid": cid, "json": json.dumps(items), "su": sick_until, "sf": sick_fate},
        )
    else:
        conn.execute(
            "MATCH (c:Character {id: $cid}) "
            "SET c.temp_traits = $json, c.health = $h, c.sick_until_day = $su, c.sick_fate = $sf",
            {"cid": cid, "json": json.dumps(items), "h": int(health), "su": sick_until, "sf": sick_fate},
        )
    return sick_until, sick_fate


def add(
    conn,
    cid,
    kind,
    sev,
    now_min,
    *,
    source,
    detail="",
    by="",
    fists=False,
    hp_cost=None,
    doom_day=0,
    death_h=0.0,
) -> dict:
    configure(conn)
    kind_str = str(kind or "sickness")
    if kind_str not in KIND_TO_TRAIT:
        kind_str = "wound" if kind_str == "Wounded" else "sickness"
    trait = KIND_TO_TRAIT[kind_str]
    new_sev = max(1, min(4, int(sev)))
    now_i = int(now_min or 0)
    day_ord = _day_ord_from_min(conn, now_i)

    cost = int(HP_COST_BY_SEV[new_sev] if hp_cost is None else hp_cost)

    row = _one(
        conn,
        "MATCH (c:Character {id: $cid}) "
        "RETURN c.temp_traits, coalesce(c.health, 100), c.roles",
        {"cid": cid},
    )
    if not row:
        return {}
    raw_json, cur_health, roles = row[0], int(row[1]), list(row[2] or [])
    is_player = "Player" in roles
    items = _parse_raw_traits(raw_json)

    new_health = min(cur_health, max(10, cur_health - cost)) if cost > 0 else cur_health
    actual_lost = max(0, cur_health - new_health)

    existing = next((t for t in items if t.get("trait") == trait), None)
    if existing is not None:
        if not isinstance(existing.get("cond"), dict):
            _upgrade_legacy_in_place(existing, now_i, fists=bool(fists))
        old_cond = dict(existing["cond"])
        old_kind = str(old_cond.get("kind") or ("wound" if trait == "Wounded" else "sickness"))
        old_sev = int(old_cond.get("sev") or 1)
        old_prog = float(old_cond.get("progress") or 0.0)
        old_need = float(NEED_BY_SEV.get(old_sev, 2.0))
        old_hp_lost = int(old_cond.get("hp_lost") or 0)
        old_hp_healed = _get_hp_healed(
            old_cond, old_kind, old_sev, old_hp_lost, old_prog, old_need
        )

        merged_sev = min(4, max(old_sev, new_sev) + (1 if min(old_sev, new_sev) >= 2 else 0))
        merged_prog = old_prog * 0.5
        merged_hp_lost = old_hp_lost + actual_lost
        merged_fists = bool(old_cond.get("fists", False)) and bool(fists)
        merged_doom = int(doom_day or old_cond.get("doom_day") or 0)
        merged_dh = float(death_h or old_cond.get("death_h") or 0.0)
        merged_abed = False if is_player else (bool(old_cond.get("abed", False)) or merged_sev >= 3)

        if trait == "Ill":
            if merged_doom > 0 or old_kind == "poison" or kind_str == "poison":
                merged_kind = "poison"
            elif merged_dh > 0.0 or old_kind == "decline" or kind_str == "decline":
                merged_kind = "decline"
            else:
                merged_kind = kind_str
        else:
            merged_kind = "wound"

        old_source = str(existing.get("source") or "")
        new_source = str(source or "")
        if new_source and (new_sev >= old_sev or not old_source):
            merged_source = new_source
        else:
            merged_source = old_source or "event"
        if merged_source in NO_FATALITY_SOURCES and not (
            old_source in NO_FATALITY_SOURCES and new_source in NO_FATALITY_SOURCES
        ):
            if new_source and new_source not in NO_FATALITY_SOURCES:
                merged_source = new_source
            elif old_source and old_source not in NO_FATALITY_SOURCES:
                merged_source = old_source
            else:
                merged_source = "event"

        old_detail = str(existing.get("detail") or "")
        new_detail = str(detail or "")
        if new_detail and (new_sev >= old_sev or not old_detail):
            merged_detail = new_detail
        else:
            merged_detail = old_detail

        old_by = str(old_cond.get("by") or "")
        new_by = str(by or "")
        if new_by and (new_sev >= old_sev or not old_by):
            merged_by = new_by
        else:
            merged_by = old_by

        existing["until_min"] = COND_FOREVER
        existing["source"] = merged_source
        existing["severity"] = float(merged_sev)
        existing["detail"] = merged_detail
        existing["cond"] = {
            "kind": merged_kind,
            "sev": merged_sev,
            "progress": merged_prog,
            "hp_lost": merged_hp_lost,
            "hp_healed": old_hp_healed,
            "fists": merged_fists,
            "treated_until": int(old_cond.get("treated_until") or 0),
            "abed": merged_abed,
            "bed_min": int(old_cond.get("bed_min") or 0),
            "exert_day": int(old_cond.get("exert_day") or 0),
            "by": merged_by,
            "at": now_i,
            "doom_day": merged_doom,
            "death_h": merged_dh,
        }
        if old_cond.get("doom_lifted") and merged_doom == 0:
            existing["cond"]["doom_lifted"] = True
        result_entry = existing
    else:
        abed_init = False if is_player else (new_sev >= 3)
        result_entry = {
            "trait": trait,
            "until_min": COND_FOREVER,
            "source": str(source or "event"),
            "severity": float(new_sev),
            "detail": str(detail or ""),
            "cond": {
                "kind": kind_str,
                "sev": new_sev,
                "progress": 0.0,
                "hp_lost": actual_lost,
                "hp_healed": 0,
                "fists": bool(fists),
                "treated_until": 0,
                "abed": abed_init,
                "bed_min": 0,
                "exert_day": 0,
                "by": str(by or ""),
                "at": now_i,
                "doom_day": int(doom_day or 0),
                "death_h": float(death_h or 0.0),
            },
        }
        items.append(result_entry)

    _write_char_conditions(conn, cid, items, day_ord, health=new_health)
    print(
        f"[cond] add {cid} {trait} ({result_entry['cond']['kind']} sev {result_entry['cond']['sev']}, "
        f"src={result_entry['source']}) hp {cur_health}->{new_health}"
    )
    return result_entry


def conditions_of(conn, cid) -> list[dict]:
    configure(conn)
    row = _one(
        conn,
        "MATCH (c:Character {id: $cid}) RETURN c.temp_traits",
        {"cid": cid},
    )
    if not row:
        return []
    items = _parse_raw_traits(row[0])
    conds = [
        t for t in items
        if isinstance(t.get("cond"), dict) and t.get("trait") in ("Wounded", "Ill")
    ]
    conds.reverse()
    conds.sort(key=lambda t: int((t.get("cond") or {}).get("at") or 0), reverse=True)
    return conds


def _sev_of(c) -> int:
    if not isinstance(c, dict):
        return 0
    inner = c.get("cond")
    if isinstance(inner, dict) and "sev" in inner:
        return int(inner["sev"] or 0)
    if "sev" in c:
        return int(c["sev"] or 0)
    if "severity" in c:
        return int(float(c["severity"] or 0))
    return 0


def worst_sev(conds) -> int:
    if not conds:
        return 0
    return max((_sev_of(c) for c in conds), default=0)


def roll_penalty(conds) -> int:
    if not conds:
        return 0
    return max((ROLL_PENALTY_BY_SEV.get(_sev_of(c), 0) for c in conds), default=0)


def remove(conn, cid, trait) -> None:
    configure(conn)
    row = _one(
        conn,
        "MATCH (c:Character {id: $cid}) RETURN c.temp_traits",
        {"cid": cid},
    )
    if not row:
        return None
    items = _parse_raw_traits(row[0])
    filtered = [t for t in items if t.get("trait") != trait]
    day_ord = _day_ord_from_min(conn, 0)
    _write_char_conditions(conn, cid, filtered, day_ord)
    print(f"[cond] remove {cid} {trait}")
    return None


def note_bed(conn, cid, minutes, now_min) -> None:
    configure(conn)
    row = _one(
        conn,
        "MATCH (c:Character {id: $cid}) RETURN c.temp_traits",
        {"cid": cid},
    )
    if not row:
        return None
    items = _parse_raw_traits(row[0])
    changed = False
    add_m = max(0, int(minutes or 0))
    for t in items:
        c = t.get("cond")
        if isinstance(c, dict):
            c["bed_min"] = int(c.get("bed_min") or 0) + add_m
            changed = True
    if changed:
        conn.execute(
            "MATCH (c:Character {id: $cid}) SET c.temp_traits = $json",
            {"cid": cid, "json": json.dumps(items)},
        )
        print(f"[cond] note_bed {cid} +{add_m}m")
    return None


def note_exertion(conn, cid, day_ord) -> None:
    configure(conn)
    row = _one(
        conn,
        "MATCH (c:Character {id: $cid}) RETURN c.temp_traits",
        {"cid": cid},
    )
    if not row:
        return None
    items = _parse_raw_traits(row[0])
    changed = False
    d_ord = int(day_ord or 0)
    for t in items:
        c = t.get("cond")
        if isinstance(c, dict):
            c["exert_day"] = d_ord
            changed = True
    if changed:
        conn.execute(
            "MATCH (c:Character {id: $cid}) SET c.temp_traits = $json",
            {"cid": cid, "json": json.dumps(items)},
        )
        print(f"[cond] note_exertion {cid} day={d_ord}")
    return None


def _finish_recovery_effects(
    conn,
    cid: str,
    entry: dict,
    now_min: int,
    *,
    physician_cid: str | None = None,
    is_placeholder: bool = False,
    is_player: bool = False,
    events: list | None = None,
) -> None:
    cond = entry.get("cond") or {}
    kind = str(cond.get("kind") or "sickness")
    sev = int(cond.get("sev") or 1)
    trait = str(entry.get("trait") or "")

    if kind == "wound" and sev == 4:
        try:
            v_row = _one(
                conn,
                "MATCH (c:Character {id: $cid}) RETURN coalesce(c.visible_traits, [])",
                {"cid": cid},
            )
            if v_row is not None:
                vis = list(v_row[0] or [])
                if "Old Wound" not in vis:
                    vis.append("Old Wound")
                    conn.execute(
                        "MATCH (c:Character {id: $cid}) SET c.visible_traits = $v",
                        {"cid": cid, "v": vis},
                    )
        except Exception as exc:
            print(f"[cond] Old Wound trait skipped for {cid}: {exc}")

    if sev >= 3:
        try:
            from db import temp_traits_engine as _tte
            _tte.add_temp_trait(
                conn, cid, "Convalescing", 1440, int(now_min), source="recovery"
            )
        except Exception as exc:
            print(f"[cond] Convalescing skipped for {cid}: {exc}")

    if trait == "Ill" or kind in ("sickness", "decline", "poison"):
        if not is_placeholder:
            try:
                from db import life_deeds
                life_deeds.illness_survived(conn, cid, int(now_min), "")
                if physician_cid:
                    life_deeds.nursed(conn, physician_cid, cid, int(now_min), "")
            except Exception as exc:
                print(f"[cond] illness deeds skipped for {cid}: {exc}")
        if physician_cid is None and sev >= 3 and events is not None and not is_placeholder and not is_player:
            try:
                from db import word
                word.send_word(
                    conn,
                    facts=[f"{word.tok(cid)} has risen from the sickbed and will live."],
                    subjects=[cid],
                    origin_id=None,
                    scope="auto",
                    kind="recovery",
                    at_minute=int(now_min),
                )
            except Exception as exc:
                print(f"[cond] recovery word skipped for {cid}: {exc}")


def _needs_antidote_today(cond, day_ord) -> bool:
    """A poison whose doom is still ahead and whose antidote roll for today is not yet spent."""
    return (
        str(cond.get("kind") or "sickness") == "poison"
        and int(cond.get("doom_day") or 0) > day_ord
        and int(cond.get("doom_roll_day") or 0) < day_ord
    )


def _is_untended(cond, now_i, day_ord) -> bool:
    """THE predicate `treat` answers "already tended" by, kept in one place so a caller that must
    decide BEFORE treating (a healer's fee) cannot drift from it: a condition is tended while its
    last treatment still runs (`treated_until`) or it was rolled today (`doom_roll_day` /
    `tended_day`) - unless it is a poison whose antidote roll for today is still owed."""
    prev_treated_until = int(cond.get("treated_until") or 0)
    already_rolled_today = day_ord > 0 and (
        int(cond.get("doom_roll_day") or 0) >= day_ord
        or int(cond.get("tended_day") or 0) >= day_ord
    )
    if ((prev_treated_until > now_i or already_rolled_today)
            and not _needs_antidote_today(cond, day_ord)):
        return False
    return True


def is_untended_today(conn, entry, now_min) -> bool:
    """True when a treatment of this condition entry (one of `conditions_of`'s dicts, with its
    `cond`) would roll today, False when `treat` would answer `already_tended`."""
    cond = entry.get("cond") if isinstance(entry, dict) else None
    if not isinstance(cond, dict):
        return True          # a legacy entry: treat upgrades it in place and rolls
    now_i = int(now_min or 0)
    return _is_untended(cond, now_i, _day_ord_from_min(conn, now_i))


def treat(conn, physician_cid, patient_cid, now_min, condition_name=None) -> dict:
    configure(conn)
    try:
        p_row = _one(
            conn,
            "MATCH (c:Character {id: $id}) RETURN c.name, "
            "coalesce(c.visible_traits, []), coalesce(c.hidden_traits, [])",
            {"id": physician_cid},
        )
        if not p_row:
            return {"success": False, "reason": "Physician not found"}
        p_name = p_row[0] or "the physician"
        p_traits = list(p_row[1] or []) + list(p_row[2] or [])

        pt_row = _one(
            conn,
            "MATCH (c:Character {id: $id}) RETURN c.name, c.temp_traits, "
            "coalesce(c.health, 100), c.roles",
            {"id": patient_cid},
        )
        if not pt_row:
            return {"success": False, "reason": "Patient not found"}
        pt_name = pt_row[0] or patient_cid
        items = _parse_raw_traits(pt_row[1])
        cur_health = int(pt_row[2])
        # A treatment's deeds (illness_survived, nursed) were never gated on
        # the patient being a placeholder (only the daily sickbed pass was).
        is_placeholder = False
        is_player = "Player" in list(pt_row[3] or [])

        now_i = int(now_min or 0)
        day_ord = _day_ord_from_min(conn, now_i)

        # Upgrade any legacy Wounded / Ill entry without 'cond' in place to sev 1.
        for it in items:
            if it.get("trait") in ("Wounded", "Ill") and not isinstance(it.get("cond"), dict):
                _upgrade_legacy_in_place(it, now_i)

        cond_entries = [
            it for it in items
            if isinstance(it.get("cond"), dict) and it.get("trait") in ("Wounded", "Ill")
        ]
        target = None
        if condition_name:
            target = next((it for it in cond_entries if it.get("trait") == condition_name), None)
        elif cond_entries:
            target = max(
                cond_entries,
                key=lambda it: (
                    (
                        int(it["cond"].get("treated_until") or 0) <= now_i
                        and not (
                            day_ord > 0
                            and int(it["cond"].get("tended_day") or 0) >= day_ord
                        )
                    )
                    or (
                        it["cond"].get("kind") == "poison"
                        and int(it["cond"].get("doom_day") or 0) > day_ord
                        and int(it["cond"].get("doom_roll_day") or 0) < day_ord
                    ),
                    int(it["cond"].get("sev") or 1),
                    int(it["cond"].get("at") or 0),
                ),
            )

        # Legacy Feverish fallback (physician_seek_probe / old saves).
        if target is None and condition_name == "Feverish":
            fev = next((it for it in items if it.get("trait") == "Feverish"), None)
            dc = 65
            bonus = 10 if ("Intelligent" in p_traits or "Genius" in p_traits) else 0
            roll = _roll_int(1, 100, seed=f"treat_fev:{patient_cid}:{physician_cid}:{day_ord}") + bonus
            print(f"[cond] treat {p_name} -> {pt_name} (Feverish): roll {roll} vs DC {dc}")
            if roll >= dc:
                if fev is not None:
                    items = [it for it in items if it.get("trait") != "Feverish"]
                    _write_char_conditions(conn, patient_cid, items, day_ord)
                try:
                    from db import temp_traits_engine as _tte
                    _tte.add_temp_trait(
                        conn, patient_cid, "Convalescing", 720, now_i, source="treatment"
                    )
                except Exception:
                    pass
                try:
                    from db import affect
                    affect.feel(conn, patient_cid, mood="calm")
                except Exception:
                    pass
                try:
                    from db import life_deeds
                    life_deeds.illness_survived(conn, patient_cid, now_i, "the fever")
                    life_deeds.nursed(conn, physician_cid, patient_cid, now_i, "the fever")
                except Exception:
                    pass
                return {
                    "success": True,
                    "botched": False,
                    "recovered": True,
                    "roll": roll,
                    "dc": dc,
                    "message": f"{p_name} successfully treated {pt_name}'s Feverish.",
                }
            elif roll < 20:
                try:
                    from db import affect
                    affect.feel(conn, patient_cid, stress=20)
                except Exception:
                    pass
                return {
                    "success": False,
                    "botched": True,
                    "recovered": False,
                    "roll": roll,
                    "dc": dc,
                    "message": f"{p_name}'s treatment of {pt_name} failed disastrously.",
                }
            return {
                "success": False,
                "botched": False,
                "recovered": False,
                "roll": roll,
                "dc": dc,
                "message": f"{p_name}'s treatment yielded no improvement.",
            }

        if target is None:
            return {"success": False, "reason": "Condition not found"}

        cond = target["cond"]
        sev = int(cond.get("sev") or 1)
        t_name = str(target.get("trait") or "Ill")
        kind = str(cond.get("kind") or "sickness")
        doom_day = int(cond.get("doom_day") or 0)
        dc = 50 if sev <= 2 else 65

        needs_antidote_today = _needs_antidote_today(cond, day_ord)
        prev_treated_until = int(cond.get("treated_until") or 0)
        if not _is_untended(cond, now_i, day_ord):
            return {
                "success": False,
                "botched": False,
                "recovered": False,
                "already_tended": True,
                "doom_lifted": bool(cond.get("doom_lifted")),
                "progress": float(cond.get("progress") or 0.0),
                "treated_until": prev_treated_until,
                "roll": 0,
                "dc": dc,
                "message": f"{p_name} has already tended {pt_name}; the draught must do its work.",
            }

        bonus = 10 if ("Intelligent" in p_traits or "Genius" in p_traits) else 0
        roll = _roll_int(1, 100, seed=f"treat:{patient_cid}:{physician_cid}:{int(cond.get('at') or 0)}:{day_ord}") + bonus

        need = float(NEED_BY_SEV.get(sev, 2.0))
        old_prog = float(cond.get("progress") or 0.0)
        hp_lost = int(cond.get("hp_lost") or 0)
        cap = _heal_cap(kind, sev, hp_lost)
        hp_healed = _get_hp_healed(cond, kind, sev, hp_lost, old_prog, need)
        cond["hp_healed"] = hp_healed
        if day_ord > 0:
            cond["tended_day"] = day_ord

        p_cure: float | None = None
        if needs_antidote_today:
            cond["doom_roll_day"] = day_ord
            try:
                from db import skills as _skills
                learning = int(_skills.skill_of(conn, physician_cid, "learning"))
            except Exception:
                learning = 8
            days_left = doom_day - day_ord
            p_cure = poison_cure_prob(learning, days_left)
            u = _roll_01(
                f"poison_cure:{patient_cid}:{physician_cid}:{int(cond.get('at') or 0)}:{day_ord}"
            )
            if u < p_cure:
                cond["doom_day"] = 0
                cond["doom_lifted"] = True
                cond["treated_until"] = max(prev_treated_until, now_i + 3 * 1440)
                if int(cond.get("progress_day") or 0) < day_ord:
                    new_prog = old_prog + 2.0
                    cond["progress_day"] = day_ord
                else:
                    new_prog = old_prog
                cond["progress"] = new_prog
                recovered = new_prog >= need

                if recovered:
                    heal = max(0, cap - hp_healed)
                    cur_health += heal
                    cond["hp_healed"] = hp_healed + heal
                    items = [it for it in items if it is not target]
                    _write_char_conditions(conn, patient_cid, items, day_ord, health=cur_health)
                    _finish_recovery_effects(
                        conn,
                        patient_cid,
                        target,
                        now_i,
                        physician_cid=physician_cid,
                        is_placeholder=is_placeholder,
                        is_player=is_player,
                    )
                else:
                    target_healed = min(cap, round(cap * min(1.0, new_prog / need)))
                    heal = max(0, target_healed - hp_healed)
                    cur_health += heal
                    cond["hp_healed"] = hp_healed + heal
                    _write_char_conditions(conn, patient_cid, items, day_ord, health=cur_health)

                try:
                    from db import affect
                    affect.feel(conn, patient_cid, mood="calm")
                except Exception:
                    pass
                print(
                    f"[cond] treat {p_name} -> {pt_name} ({t_name} sev {sev}, poison): "
                    f"antidote {u:.3f} < {p_cure:.3f} (learning={learning}, days_left={days_left}) "
                    f"-> doom lifted (prog={new_prog:.1f}, recovered={recovered})"
                )
                return {
                    "success": True,
                    "botched": False,
                    "recovered": recovered,
                    "doom_lifted": True,
                    "p_cure": p_cure,
                    "progress": new_prog,
                    "treated_until": cond["treated_until"],
                    "roll": roll,
                    "dc": dc,
                    "message": (
                        f"{p_name} successfully treated {pt_name}'s {t_name} and broke the poison."
                        + (f" {pt_name} is now convalescing." if recovered else "")
                    ),
                }

            if prev_treated_until > now_i:
                cond["treated_until"] = max(prev_treated_until, (day_ord + 1) * 1440 + 720)
                _write_char_conditions(conn, patient_cid, items, day_ord)
                print(
                    f"[cond] treat {p_name} -> {pt_name} ({t_name} sev {sev}, poison): "
                    f"antidote {u:.3f} >= {p_cure:.3f} (learning={learning}, days_left={days_left}) "
                    f"-> doom holds"
                )
                return {
                    "success": False,
                    "botched": False,
                    "recovered": False,
                    "doom_lifted": False,
                    "p_cure": p_cure,
                    "progress": old_prog,
                    "treated_until": cond["treated_until"],
                    "roll": roll,
                    "dc": dc,
                    "message": f"{p_name}'s draught yielded no relief against the poison.",
                }

        extra_poison = {"p_cure": p_cure} if p_cure is not None else {}

        if roll >= dc:
            if day_ord > 0 and int(cond.get("progress_day") or 0) >= day_ord:
                new_prog = old_prog
            else:
                new_prog = old_prog + 2.0
                if day_ord > 0:
                    cond["progress_day"] = day_ord
            cond["progress"] = new_prog
            cond["treated_until"] = now_i + 3 * 1440
            doomed = kind == "poison" and int(cond.get("doom_day") or 0) > 0
            recovered = (new_prog >= need) and not doomed

            if recovered:
                heal = max(0, cap - hp_healed)
                cur_health += heal
                cond["hp_healed"] = hp_healed + heal
                items = [it for it in items if it is not target]
                _write_char_conditions(conn, patient_cid, items, day_ord, health=cur_health)
                _finish_recovery_effects(
                    conn,
                    patient_cid,
                    target,
                    now_i,
                    physician_cid=physician_cid,
                    is_placeholder=is_placeholder,
                    is_player=is_player,
                )
            else:
                target_healed = min(cap, round(cap * min(1.0, new_prog / need)))
                heal = max(0, target_healed - hp_healed)
                cur_health += heal
                cond["hp_healed"] = hp_healed + heal
                _write_char_conditions(conn, patient_cid, items, day_ord, health=cur_health)

            try:
                from db import affect
                affect.feel(conn, patient_cid, mood="calm")
            except Exception:
                pass
            print(
                f"[cond] treat {p_name} -> {pt_name} ({t_name} sev {sev}): "
                f"roll {roll} vs DC {dc} -> success (prog={new_prog:.1f}, recovered={recovered})"
            )
            return {
                "success": True,
                "botched": False,
                "recovered": recovered,
                "doom_lifted": False,
                **extra_poison,
                "progress": new_prog,
                "treated_until": cond["treated_until"],
                "roll": roll,
                "dc": dc,
                "message": (
                    f"{p_name} successfully treated {pt_name}'s {t_name}."
                    + (f" {pt_name} is now convalescing." if recovered else "")
                ),
            }
        elif roll < 20:
            new_prog = max(0.0, old_prog - 1.0)
            cond["progress"] = new_prog
            _write_char_conditions(conn, patient_cid, items, day_ord)
            try:
                from db import affect
                affect.feel(conn, patient_cid, stress=20)
            except Exception:
                pass
            print(
                f"[cond] treat {p_name} -> {pt_name} ({t_name} sev {sev}): "
                f"roll {roll} vs DC {dc} -> botch (prog={new_prog:.1f})"
            )
            return {
                "success": False,
                "botched": True,
                "recovered": False,
                "doom_lifted": False,
                **extra_poison,
                "progress": new_prog,
                "roll": roll,
                "dc": dc,
                "message": f"{p_name}'s treatment failed disastrously! {pt_name}'s {t_name} worsened.",
            }
        else:
            _write_char_conditions(conn, patient_cid, items, day_ord)
            print(
                f"[cond] treat {p_name} -> {pt_name} ({t_name} sev {sev}): "
                f"roll {roll} vs DC {dc} -> no change"
            )
            return {
                "success": False,
                "botched": False,
                "recovered": False,
                "doom_lifted": False,
                **extra_poison,
                "progress": old_prog,
                "roll": roll,
                "dc": dc,
                "message": f"{p_name}'s treatment yielded no improvement.",
            }
    except Exception as exc:
        print(f"[cond] treat error: {exc}")
        return {"success": False, "reason": str(exc)}


def apply_herbal_remedy(conn, cid, now_min, cure_bonus=0.25, *, healer_cid=None, learning=None) -> dict:
    """Apply an herbal remedy: advance illness/wound recovery and roll poison_cure_prob with bonus."""
    configure(conn)
    row = _one(conn, "MATCH (c:Character {id: $id}) RETURN c.temp_traits, coalesce(c.health, 100), c.roles", {"id": cid})
    if not row: return {"ok": False, "reason": "not_found"}
    items, cur_health, is_player = _parse_raw_traits(row[0]), int(row[1]), ("Player" in list(row[2] or []))
    now_i, day_ord = int(now_min or 0), _day_ord_from_min(conn, int(now_min or 0))
    for it in items:
        if it.get("trait") in ("Wounded", "Ill") and not isinstance(it.get("cond"), dict): _upgrade_legacy_in_place(it, now_i)
    conds = [it for it in items if isinstance(it.get("cond"), dict) and it.get("trait") in ("Wounded", "Ill")]
    if not conds:
        if any(it.get("trait") == "Feverish" for it in items):
            _write_char_conditions(conn, cid, [it for it in items if it.get("trait") != "Feverish"], day_ord)
            return {"ok": True, "treated": True, "kind": "sickness", "trait": "Feverish", "recovered": True, "doom_lifted": False, "p_cure": None, "health": cur_health}
        return {"ok": True, "treated": False, "recovered": False, "doom_lifted": False, "p_cure": None, "health": cur_health}
    target = max(conds, key=lambda it: (it["cond"].get("kind") == "poison" and int(it["cond"].get("doom_day") or 0) > 0, int(it["cond"].get("sev") or 1), int(it["cond"].get("at") or 0)))
    cond = target["cond"]
    kind, sev = str(cond.get("kind") or "sickness"), int(cond.get("sev") or 1)
    need, old_prog, hp_lost = float(NEED_BY_SEV.get(sev, 2.0)), float(cond.get("progress") or 0.0), int(cond.get("hp_lost") or 0)
    cap, hp_healed = _heal_cap(kind, sev, hp_lost), _get_hp_healed(cond, kind, sev, hp_lost, old_prog, need)
    doom_lifted, p_cure, doom_day = False, None, int(cond.get("doom_day") or 0)
    if kind == "poison" and doom_day > day_ord:
        try:
            from db import skills as _skills
            lrn = int(learning) if learning is not None else int(_skills.skill_of(conn, healer_cid or cid, "learning"))
        except Exception: lrn = 8
        p_cure = min(0.90, max(0.0, poison_cure_prob(lrn, doom_day - day_ord) + max(0.0, float(cure_bonus or 0.0))))
        if _roll_01(f"herbal_remedy:{cid}:{int(cond.get('at') or 0)}:{now_i}:{day_ord}") < p_cure:
            cond["doom_day"], cond["doom_lifted"], doom_lifted = 0, True, True
    new_prog = old_prog + (2.0 if doom_lifted else 1.5)
    cond["progress"], cond["treated_until"] = new_prog, max(int(cond.get("treated_until") or 0), now_i + 2 * 1440)
    recovered = (new_prog >= need) and not (kind == "poison" and int(cond.get("doom_day") or 0) > 0)
    if recovered:
        heal = max(0, cap - hp_healed); cur_health += heal; cond["hp_healed"] = hp_healed + heal
        _write_char_conditions(conn, cid, [it for it in items if it is not target], day_ord, health=cur_health)
        _finish_recovery_effects(conn, cid, target, now_i, physician_cid=healer_cid, is_placeholder=False, is_player=is_player)
    else:
        heal = max(0, min(cap, round(cap * min(1.0, new_prog / need))) - hp_healed); cur_health += heal; cond["hp_healed"] = hp_healed + heal
        _write_char_conditions(conn, cid, items, day_ord, health=cur_health)
    return {"ok": True, "treated": True, "kind": kind, "trait": target.get("trait"), "progress": new_prog, "recovered": recovered, "doom_lifted": doom_lifted, "p_cure": p_cure, "health": cur_health, "healed_hp": heal}


def _fort_containing(conn, cid: str) -> str | None:
    """Return the Fortification id whose own CONTAINS tree holds `cid`
    (never falling back to other settlements in the same county)."""
    from db import word as _word, life_deeds as _ld
    tree = _word.loc_tree(conn)
    if tree is not None:
        loc_id = _ld.location_of(conn, cid)
        if not loc_id:
            return None
        parents_of, _, type_of = tree
        loc_type = type_of.get(loc_id, "")
        for _hop in range(4):
            if loc_type == "Fortification":
                return loc_id
            if loc_type not in ("Room", "Structure", "Window", "AssetPoint"):
                return None
            ps = parents_of.get(loc_id)
            if not ps:
                return None
            loc_id = ps[0]
            loc_type = type_of.get(loc_id, "")
        return None
    row = _one(
        conn,
        "MATCH (c:Character {id: $cid})-[:LOCATED_IN]->(l:LocationNode) "
        "RETURN l.id, l.type ORDER BY l.id LIMIT 1",
        {"cid": cid},
    )
    if not row:
        return None
    loc_id, loc_type = row[0], row[1]
    for _hop in range(4):
        if loc_type == "Fortification":
            return loc_id
        if loc_type not in ("Room", "Structure", "Window", "AssetPoint"):
            return None
        parent = _one(
            conn,
            "MATCH (p:LocationNode)-[:CONTAINS]->(l:LocationNode {id: $lid}) "
            "RETURN p.id, p.type ORDER BY p.id LIMIT 1",
            {"lid": loc_id},
        )
        if not parent:
            return None
        loc_id, loc_type = parent[0], parent[1]
    return loc_id if loc_type == "Fortification" else None


def bed_pins(conn, fort_id) -> dict[str, str]:
    configure(conn)
    if not fort_id:
        return {}
    tree_nodes = {fort_id}
    try:
        for (sid,) in _rows(
            conn,
            "MATCH (f:LocationNode {id: $fid})-[:CONTAINS]->(b:LocationNode) RETURN b.id",
            {"fid": fort_id},
        ):
            tree_nodes.add(sid)
        for (rid,) in _rows(
            conn,
            "MATCH (f:LocationNode {id: $fid})-[:CONTAINS]->(b:LocationNode)"
            "-[:CONTAINS]->(r:LocationNode) RETURN r.id",
            {"fid": fort_id},
        ):
            tree_nodes.add(rid)
    except Exception:
        pass

    out: dict[str, str] = {}
    try:
        candidates = _rows(
            conn,
            "MATCH (c:Character)-[:SLEEPS_AT]->(r:LocationNode) "
            "WHERE coalesce(c.is_dead, false) = false "
            # Only souls keeping to bed: live_overrides calls this on the pulse, and a
            # scan of every sleeper with any temp trait is the slow way (json.dumps
            # writes '"abed": true'; the Python check below is the real test).
            "AND c.temp_traits CONTAINS '\"abed\": true' "
            "OPTIONAL MATCH (c)-[:LOCATED_IN]->(l:LocationNode) "
            "RETURN c.id, c.roles, c.temp_traits, r.id, l.id",
        )
    except Exception:
        return out

    for cid, roles, raw_traits, bed_room, loc_id in candidates:
        if not cid or not bed_room:
            continue
        if "Player" in list(roles or []):
            continue
        if bed_room not in tree_nodes and (loc_id not in tree_nodes):
            continue
        items = _parse_raw_traits(raw_traits)
        if any(isinstance(t.get("cond"), dict) and bool(t["cond"].get("abed")) for t in items):
            out[cid] = bed_room
    return out


def _age_on(dob, day_ord: int) -> int:
    if not dob or not hasattr(dob, "year"):
        return 30
    d = _date_cls.fromordinal(int(day_ord))
    return d.year - dob.year - ((d.month, d.day) < (dob.month, dob.day))


def _normalize_census_rows(conn, rows) -> list[dict]:
    if rows is None:
        raw = _rows(
            conn,
            "MATCH (c:Character) WHERE c.dob IS NOT NULL "
            "AND coalesce(c.is_dead, false) = false "
            "RETURN c.id, c.name, c.dob, c.gender, coalesce(c.health, 80), "
            "coalesce(c.is_noble, false), coalesce(c.is_placeholder, false), "
            "c.roles, coalesce(c.sick_until_day, 0), coalesce(c.sick_fate, ''), "
            "coalesce(c.visible_traits, []), coalesce(c.hidden_traits, []), "
            "coalesce(c.temp_traits, '[]')",
        )
        from db import vampire as _vamp
        return [
            {
                "cid": r[0],
                "name": r[1],
                "dob": r[2],
                "gender": r[3] or "",
                "health": int(r[4]),
                "noble": bool(r[5]),
                "placeholder": bool(r[6]),
                "roles": list(r[7] or []),
                "sick_until": int(r[8]),
                "sick_fate": r[9] or "",
                "visible_traits": list(r[10] or []),
                "hidden_traits": list(r[11] or []),
                "temp_traits": r[12] or "[]",
                "vampire": _vamp.is_vampire(r[11]),
            }
            for r in raw
        ]

    if isinstance(rows, dict):
        row_list = list(rows.values())
    else:
        row_list = list(rows)

    if not row_list:
        return []

    # Convert any tuple rows and enrich missing temp_traits / visible_traits in bulk.
    norm: list[dict] = []
    need_enrich: list[str] = []
    for r in row_list:
        if isinstance(r, dict):
            norm.append(r)
            if "temp_traits" not in r or "visible_traits" not in r or "hidden_traits" not in r:
                need_enrich.append(r["cid"])
        elif isinstance(r, (tuple, list)) and len(r) >= 10:
            d = {
                "cid": r[0],
                "name": r[1],
                "dob": r[2],
                "gender": r[3] or "",
                "health": int(r[4]),
                "noble": bool(r[5]),
                "placeholder": bool(r[6]),
                "roles": list(r[7] or []),
                "sick_until": int(r[8]),
                "sick_fate": r[9] or "",
            }
            need_enrich.append(d["cid"])
            norm.append(d)

    if need_enrich:
        by_id = {}
        for i in range(0, len(need_enrich), 400):
            chunk = need_enrich[i:i + 400]
            for cid, vt, ht, tt, hp, su, sf, roles in _rows(
                conn,
                "MATCH (c:Character) WHERE c.id IN $ids "
                "RETURN c.id, coalesce(c.visible_traits, []), "
                "coalesce(c.hidden_traits, []), coalesce(c.temp_traits, '[]'), "
                "coalesce(c.health, 80), coalesce(c.sick_until_day, 0), "
                "coalesce(c.sick_fate, ''), c.roles",
                {"ids": chunk},
            ):
                by_id[cid] = (
                    list(vt or []),
                    list(ht or []),
                    tt or "[]",
                    int(hp),
                    int(su),
                    sf or "",
                    list(roles or []),
                )
        for d in norm:
            extra = by_id.get(d["cid"])
            if extra:
                d.setdefault("visible_traits", extra[0])
                d.setdefault("hidden_traits", extra[1])
                d["temp_traits"] = extra[2]
                d["health"] = extra[3]
                d["sick_until"] = extra[4]
                d["sick_fate"] = extra[5]
                d.setdefault("roles", extra[6])
    return norm


def daily(conn, day_ord, rows, events, state) -> dict:
    configure(conn)
    d_ord = int(day_ord)
    day_min = d_ord * 1440
    row_list = _normalize_census_rows(conn, rows)

    killed: set[str] = set()
    deaths = {"wounds": 0, "illness": 0, "poison": 0}
    to_kill: list[tuple[str, str, str, int]] = []
    baseline_heal_rows: list[dict] = []
    is_first_day = bool(state and int(state.get("first_day") or 0) == d_ord)
    besieged_cids = _besieged_cids(conn, d_ord)

    for row in row_list:
        cid = row["cid"]
        roles = list(row.get("roles") or [])
        is_player = "Player" in roles
        is_placeholder = bool(row.get("placeholder"))
        cur_health = int(row.get("health", 80))
        vis_traits = list(row.get("visible_traits") or [])
        hid_traits = list(row.get("hidden_traits") or [])
        all_traits = set(vis_traits) | set(hid_traits)
        age = _age_on(row.get("dob"), d_ord)
        sick_until_col = int(row.get("sick_until") or 0)
        sick_fate_col = str(row.get("sick_fate") or "")

        items = _parse_raw_traits(row.get("temp_traits"))
        dirty = False

        # Upgrade any legacy Wounded / Ill entry without 'cond'.
        for it in items:
            if it.get("trait") in ("Wounded", "Ill") and not isinstance(it.get("cond"), dict):
                if int(it.get("until_min") or 0) > day_min:
                    _upgrade_legacy_in_place(it, day_min)
                    dirty = True

        has_cond = any(isinstance(it.get("cond"), dict) for it in items)

        # Old saves: a soul with sick_until_day > today and no condition gets
        # sickness sev 3 (source="legacy") once (without ticking on its conversion day).
        if not has_cond and sick_until_col > d_ord:
            is_doomed_legacy = sick_fate_col == "doomed"
            leg_kind = "poison" if is_doomed_legacy else "sickness"
            leg_sev = 4 if is_doomed_legacy else 3
            leg_hp_lost = min(HP_COST_BY_SEV[leg_sev], max(0, 80 - cur_health))
            items.append({
                "trait": "Ill",
                "until_min": COND_FOREVER,
                "source": "legacy",
                "severity": float(leg_sev),
                "detail": "a fever",
                "cond": {
                    "kind": leg_kind,
                    "sev": leg_sev,
                    "progress": 0.0,
                    "hp_lost": leg_hp_lost,
                    "hp_healed": 0,
                    "fists": False,
                    "treated_until": 0,
                    "abed": not is_player,
                    "bed_min": 0,
                    "exert_day": 0,
                    "by": "",
                    "at": day_min,
                    "doom_day": sick_until_col if is_doomed_legacy else 0,
                    "death_h": 0.0,
                },
            })
            dirty = True
            print(f"[cond] legacy sickbed converted for {cid} (sev {leg_sev})")

        is_drunk = any(
            t.get("trait") in ("Drunk", "Tipsy") and int(t.get("until_min") or 0) > day_min
            for t in items
        )

        soul_died = False
        if has_cond:
            dirty = True
            new_items: list[dict] = []
            recovered_entries: list[dict] = []

            for entry in items:
                cond = entry.get("cond")
                if not isinstance(cond, dict):
                    new_items.append(entry)
                    continue

                kind = str(cond.get("kind") or "sickness")
                sev = int(cond.get("sev") or 1)
                need = float(NEED_BY_SEV.get(sev, 2.0))

                if (
                    sick_fate_col == "doomed"
                    and int(cond.get("doom_day") or 0) == 0
                    and not cond.get("doom_lifted")
                ):
                    kind = "poison"
                    cond["kind"] = "poison"
                    at_day = (int(cond.get("at") or 0) // 1440) or d_ord
                    cond["doom_day"] = at_day + 5

                exert_day = int(cond.get("exert_day") or 0)
                exerted = (exert_day > 0 and exert_day in (d_ord, d_ord - 1))
                cond["exert_day"] = 0

                if is_player:
                    bed_min = int(cond.get("bed_min") or 0)
                    was_abed = bed_min >= 960
                    cond["bed_min"] = 0
                    if exerted:
                        gained = 0.1
                    else:
                        clamped = max(0.0, min(1.0, (bed_min - 480.0) / 960.0))
                        gained = 0.4 + 0.6 * clamped
                else:
                    was_abed = bool(cond.get("abed"))
                    if exerted or is_drunk:
                        gained = 0.1
                    elif was_abed:
                        gained = 1.0
                    else:
                        gained = 0.4

                old_prog = float(cond.get("progress") or 0.0)
                new_prog = old_prog + gained
                cond["progress"] = new_prog

                doom_day = int(cond.get("doom_day") or 0)
                if kind == "poison" and doom_day > 0 and d_ord >= doom_day:
                    at_kill = day_min + 6 * 60
                    to_kill.append((cid, "illness", "poison", at_kill))
                    soul_died = True
                    new_items.append(entry)
                    break

                hp_lost = int(cond.get("hp_lost") or 0)
                hp_healed = _get_hp_healed(cond, kind, sev, hp_lost, old_prog, need)
                cond["hp_healed"] = hp_healed

                # Worsening / decline roll (runs BEFORE the recovery check).
                treated_until = int(cond.get("treated_until") or 0)
                if 0 < treated_until < 100_000 * 1440 < day_min:
                    treated_until = (d_ord + 2) * 1440
                    cond["treated_until"] = treated_until
                is_treated = treated_until > day_min
                if not is_treated and treated_until != 0:
                    cond["treated_until"] = 0

                if kind == "decline":
                    base_dh = max(0.0, min(1.0, float(cond.get("death_h") or 0.0)))
                    dh = 1.0 - ((1.0 - base_dh) ** gained)
                    if is_treated:
                        dh *= 0.5
                    if dh > 0.0 and _roll_01(f"{cid}:{d_ord}:worsen:decline") < dh:
                        at_kill = day_min + 6 * 60
                        to_kill.append((cid, "illness", "illness", at_kill))
                        soul_died = True
                        new_items.append(entry)
                        break
                elif (
                    not is_treated
                    and not (kind == "wound" and bool(cond.get("fists")))
                    and str(entry.get("source") or "") not in NO_FATALITY_SOURCES
                ):
                    p_worsen = float(WORSEN_BASE.get(sev, 0.0))
                    if p_worsen > 0.0:
                        if was_abed:
                            p_worsen *= 0.5
                        if exerted:
                            p_worsen *= 2.0
                        if "Frail" in all_traits:
                            p_worsen *= 1.5
                        if "Strong" in all_traits:
                            p_worsen *= 0.6
                        eff_age = age
                        if row.get("vampire") and age >= 60:
                            try:
                                from db import vampire as _vamp_c
                                _pr = _one(conn, "MATCH (c:Character {id: $id}) RETURN c.physique",
                                           {"id": cid})
                                eff_age = _vamp_c.apparent_age(_pr[0] if _pr else None, age)
                            except Exception:
                                pass
                        if eff_age >= 60:
                            p_worsen *= 1.5
                        if cur_health < 30:
                            p_worsen *= 1.5

                        if _roll_01(f"{cid}:{d_ord}:worsen:{entry.get('trait')}") < p_worsen:
                            if sev >= 4:
                                kill_cause = "wounds" if kind == "wound" else "illness"
                                bucket = (
                                    "wounds"
                                    if kind == "wound"
                                    else ("poison" if kind == "poison" else "illness")
                                )
                                at_kill = day_min + 6 * 60
                                to_kill.append((cid, kill_cause, bucket, at_kill))
                                soul_died = True
                                new_items.append(entry)
                                break
                            else:
                                next_sev = sev + 1
                                extra_cost = max(
                                    0, HP_COST_BY_SEV[next_sev] - max(hp_lost, HP_COST_BY_SEV[sev])
                                )
                                next_h = min(cur_health, max(10, cur_health - extra_cost))
                                actual_extra = max(0, cur_health - next_h)
                                cur_health = next_h
                                hp_lost = hp_lost + actual_extra
                                new_prog = new_prog * 0.5
                                sev = next_sev
                                need = float(NEED_BY_SEV.get(sev, 2.0))
                                cond["sev"] = next_sev
                                entry["severity"] = float(next_sev)
                                cond["progress"] = new_prog
                                cond["hp_lost"] = hp_lost
                                print(
                                    f"[cond] {cid} worsened {entry.get('trait')} "
                                    f"({kind}) -> sev {next_sev} hp->{cur_health}"
                                )

                cap = _heal_cap(kind, sev, hp_lost)
                if new_prog >= need and doom_day <= 0:
                    heal = max(0, cap - hp_healed)
                    cur_health += heal
                    cond["hp_healed"] = hp_healed + heal
                    recovered_entries.append(entry)
                    print(
                        f"[cond] {cid} recovered from {entry.get('trait')} "
                        f"({kind} sev {sev}) hp->{cur_health}"
                    )
                    continue

                target_healed = min(cap, round(cap * min(1.0, new_prog / need)))
                heal = max(0, target_healed - hp_healed)
                cur_health += heal
                cond["hp_healed"] = hp_healed + heal

                # Keep to bed decision for the coming day (NPCs only).
                if not is_player:
                    p_bed = float(BED_BASE_P.get(sev, 0.2))
                    for tr in BED_MINUS_TRAITS:
                        if tr in all_traits:
                            p_bed -= 0.2
                    for tr in BED_PLUS_TRAITS:
                        if tr in all_traits:
                            p_bed += 0.15
                    p_bed = max(0.05, min(0.99, p_bed))
                    cond["abed"] = _roll_01(f"{cid}:{d_ord}:bed") < p_bed
                else:
                    cond["abed"] = False

                new_items.append(entry)

            items = new_items
            if not soul_died:
                su, sf = _write_char_conditions(conn, cid, items, d_ord, health=cur_health)
                row["health"] = cur_health
                row["sick_until"] = su
                row["sick_fate"] = sf
                row["temp_traits"] = json.dumps(items)
                for rec_entry in recovered_entries:
                    _finish_recovery_effects(
                        conn,
                        cid,
                        rec_entry,
                        day_min + 8 * 60,
                        is_placeholder=is_placeholder,
                        is_player=is_player,
                        events=events,
                    )
        elif dirty or (
            not (0 < sick_until_col <= d_ord)
            and (sick_until_col != 0 or sick_fate_col != "")
        ):
            su, sf = _write_char_conditions(conn, cid, items, d_ord, health=cur_health)
            row["sick_until"] = su
            row["sick_fate"] = sf
            row["temp_traits"] = json.dumps(items)

        is_starving = any(
            t.get("trait") == "Starving" and int(t.get("until_min") or 0) > day_min
            for t in items
        )
        # Gentle baseline recovery (+1-2 hp/day) for non-condition health chips
        # (e.g., past deprivation, minor wear) when healthy, rested, and mortal.
        # Skipped on the world's first reckoned day; Frail caps at 75; batched in ONE UNWIND.
        if (
            not is_first_day
            and not has_cond
            and not soul_died
            and not row.get("vampire")
            and age < 65
            and not (0 < sick_until_col <= d_ord)
            and not is_starving
        ):
            heal_cap = 75 if "Frail" in all_traits else 100
            if cur_health < heal_cap:
                gain = 2 if (cur_health < 80 and not is_drunk and "Frail" not in all_traits) else 1
                new_h = min(heal_cap, cur_health + gain)
                if new_h != cur_health:
                    baseline_heal_rows.append({"id": cid, "h": int(new_h)})
                    cur_health = new_h
                    row["health"] = new_h

        # Random sickness onset (every living mortal soul not already carrying Ill).
        if not soul_died and not row.get("vampire") and not (0 < sick_until_col <= d_ord):
            has_ill = any(t.get("trait") == "Ill" for t in items)
            if not has_ill:
                p_onset = ONSET_BASE_P_DAY
                if "Frail" in all_traits:
                    p_onset *= 2.0
                if "Strong" in all_traits:
                    p_onset *= 0.5
                if age < 5:
                    p_onset *= 1.5
                elif 50 <= age <= 69:
                    p_onset *= 1.5
                elif age >= 70:
                    p_onset *= 2.5
                if cur_health < 30:
                    p_onset *= 3.0
                if is_starving:
                    p_onset *= 2.0
                if cid in besieged_cids:
                    p_onset *= 1.8

                onset_rng = _STD_RANDOM_MOD.Random(f"{cid}:{d_ord}:onset")
                if onset_rng.random() < p_onset:
                    r_sev = onset_rng.random()
                    if r_sev < 0.70:
                        on_sev = 1
                    elif r_sev < 0.92:
                        on_sev = 2
                    elif r_sev < 0.99:
                        on_sev = 3
                    else:
                        on_sev = 4
                    detail = ONSET_DETAILS[on_sev]
                    added = add(
                        conn,
                        cid,
                        "sickness",
                        on_sev,
                        day_min + 8 * 60,
                        source="onset",
                        detail=detail,
                    )
                    if added:
                        after_row = _one(
                            conn,
                            "MATCH (c:Character {id: $c}) "
                            "RETURN c.temp_traits, coalesce(c.health, 80), "
                            "coalesce(c.sick_until_day, 0), coalesce(c.sick_fate, '')",
                            {"c": cid},
                        )
                        cur_items = _parse_raw_traits(after_row[0] if after_row else "[]")
                        new_h = int(after_row[1]) if after_row else cur_health
                        su = int(after_row[2]) if after_row else 0
                        sf = str(after_row[3] or "") if after_row else ""
                        if not is_player:
                            # Roll keep-to-bed for the onset day.
                            p_bed = float(BED_BASE_P.get(on_sev, 0.2))
                            for tr in BED_MINUS_TRAITS:
                                if tr in all_traits:
                                    p_bed -= 0.2
                            for tr in BED_PLUS_TRAITS:
                                if tr in all_traits:
                                    p_bed += 0.15
                            p_bed = max(0.05, min(0.99, p_bed))
                            abed_now = _STD_RANDOM_MOD.Random(f"{cid}:{d_ord}:bed").random() < p_bed
                            for it in cur_items:
                                if it.get("trait") == "Ill" and isinstance(it.get("cond"), dict):
                                    it["cond"]["abed"] = abed_now
                            su, sf = _write_char_conditions(conn, cid, cur_items, d_ord)
                        row["health"] = new_h
                        row["sick_until"] = su
                        row["sick_fate"] = sf
                        row["temp_traits"] = json.dumps(cur_items)

    if baseline_heal_rows:
        try:
            conn.execute(
                "UNWIND $rows AS r MATCH (c:Character {id: r.id}) SET c.health = r.h",
                {"rows": baseline_heal_rows},
            )
        except Exception as exc:
            print(f"[cond] baseline recovery batch skipped: {exc}")

    # Execute deaths OUTSIDE any transaction.
    if to_kill:
        from db import death_engine
        from db import lifecycle_engine as _lc
        m = _lc._main_module()
        blocked = set(getattr(m, "active_parley_members", None) or []) if m else set()
        locations = getattr(m, "character_locations", None) if m else None
        for cid, kill_cause, bucket, at_kill in to_kill:
            if bucket == "poison":
                try:
                    _lc._mark_poison_lethal(
                        conn, cid, since_min=(d_ord - _lc.POISON_SICKBED_DAYS) * 1440
                    )
                except Exception:
                    pass
            death_engine.kill(
                conn,
                cid,
                kill_cause,
                at_minute=at_kill,
                locations=locations,
                events_out=events,
                blocked=blocked,
            )
            killed.add(cid)
            deaths[bucket] = deaths.get(bucket, 0) + 1
            print(f"[cond] {cid} died of {kill_cause} ({bucket}) on day {d_ord}")

    # Physician morning rounds: each fort's house physician treats up to 3
    # patients under that roof, worst first (including the player).
    try:
        from db import household_generator as _hg
        row_by_cid = {r["cid"]: r for r in row_list}
        physicians = [
            r["cid"]
            for r in row_list
            if r["cid"] not in killed and _hg.role_key_of(r.get("roles")) == "physician"
        ]
        riders: set[str] = set()
        if physicians:
            try:
                from db import idle_engine as _ie
                riders = set(_ie._journey_riders() or ())
            except Exception:
                riders = set()
            physicians = [p for p in physicians if p not in riders]

        if physicians:
            patient_candidates: list[tuple[str, int]] = []
            for r in row_list:
                pcid = r["cid"]
                if pcid in killed or pcid in riders:
                    continue
                p_items = _parse_raw_traits(r.get("temp_traits"))
                untreated_sevs = [
                    int(t["cond"].get("sev") or 1)
                    for t in p_items
                    if isinstance(t.get("cond"), dict)
                    and t.get("trait") in ("Wounded", "Ill")
                    and (
                        int(t["cond"].get("treated_until") or 0) <= day_min
                        or (
                            t["cond"].get("kind") == "poison"
                            and int(t["cond"].get("doom_day") or 0) > d_ord
                            and int(t["cond"].get("doom_roll_day") or 0) < d_ord
                        )
                    )
                ]
                if untreated_sevs:
                    patient_candidates.append((pcid, max(untreated_sevs)))

            if patient_candidates:
                phys_by_fort: dict[str, str] = {}
                for pcid in sorted(physicians):
                    f_id = _fort_containing(conn, pcid) or _hg._fort_around(conn, pcid)
                    if f_id and f_id not in phys_by_fort:
                        phys_by_fort[f_id] = pcid

                if phys_by_fort:
                    pats_by_fort: dict[str, list[tuple[int, str]]] = {}
                    for pat_cid, w_sev in patient_candidates:
                        f_id = _fort_containing(conn, pat_cid)
                        if f_id in phys_by_fort and pat_cid != phys_by_fort[f_id]:
                            pats_by_fort.setdefault(f_id, []).append((w_sev, pat_cid))

                    for f_id, pat_list in pats_by_fort.items():
                        phys_cid = phys_by_fort[f_id]
                        pat_list.sort(key=lambda x: (-x[0], x[1]))
                        for _sev, pat_cid in pat_list[:3]:
                            treat(conn, phys_cid, pat_cid, day_min + 9 * 60)
                            p_row = row_by_cid.get(pat_cid)
                            if p_row is not None:
                                ref = _one(
                                    conn,
                                    "MATCH (c:Character {id: $c}) "
                                    "RETURN coalesce(c.health, 80), coalesce(c.sick_until_day, 0), "
                                    "coalesce(c.sick_fate, ''), coalesce(c.temp_traits, '[]')",
                                    {"c": pat_cid},
                                )
                                if ref:
                                    p_row["health"] = int(ref[0])
                                    p_row["sick_until"] = int(ref[1])
                                    p_row["sick_fate"] = str(ref[2] or "")
                                    p_row["temp_traits"] = ref[3] or "[]"
    except Exception as exc:
        print(f"[cond] physician rounds skipped: {exc}")

    return {"killed": killed, "deaths": deaths}


def besieged_at_safe(conn, node, day_ord=None) -> dict | None:
    """Safe wrapper calling war_leaguer.besieged_at if present, else standalone fallback."""
    if conn is None or not node: return None
    try:
        from db import war_leaguer as _wl
        fn = getattr(_wl, "besieged_at", None)
        if callable(fn): return fn(conn, node, day_ord=day_ord)
        if not _wl.we.active_wars(conn): return None
        def _pack(war, sg, fort):
            dl = sg.get("days_left")
            if dl is None:
                today = int(day_ord) if day_ord is not None else _wl._today(conn)
                dl = max(0, int(sg.get("supply") or 0) - max(0, today - int(sg.get("invest_day") or today)))
            dl_i = int(dl)
            return {"war": war, "sg": sg, "fort": fort or "", "stage": _wl.siege_stage(sg),
                    "ration_tier": str(sg.get("ration_tier") or "full"), "days_left": dl_i, "larder_empty": dl_i <= 0}
        sieges = _wl._live_sieges(conn)
        if sieges:
            st = _wl.we._load_state(conn)
            for war, _det, sg, fort in sieges:
                if _wl.in_enclosure(conn, war, sg, node, st): return _pack(war, sg, fort)
        if _wl.place_locked(conn, node):
            war, _det, sg = _wl._player_siege(conn)
            if war and sg: return _pack(war, sg, _wl.siege_fort(conn, sg, war) or "")
    except Exception:
        pass
    return None


def crosses_siege(conn, src, dst, day_ord=None) -> bool:
    """True when src -> dst enters or leaves a besieged enclosure (inside moves stay free)."""
    s_src = besieged_at_safe(conn, src, day_ord) if src else None
    s_dst = besieged_at_safe(conn, dst, day_ord) if dst else None
    if not s_src and not s_dst: return False
    if s_src and s_dst and (
        (s_src.get("fort") and s_src.get("fort") == s_dst.get("fort"))
        or (not s_src.get("fort") and not s_dst.get("fort") and (s_src.get("war") or {}).get("id") == (s_dst.get("war") or {}).get("id"))
    ): return False
    try:
        from db import war_leaguer as _wl
        for sa, sb, other in ((s_src, s_dst, dst), (s_dst, s_src, src)):
            if sa and not sb and sa.get("stage") == "castle" and sa.get("fort") and other == _wl._bailey_node(conn, sa["fort"]):
                return False
    except Exception:
        pass
    return True


def _subtree_nodes(conn, roots, max_hops: int = 4) -> set[str]:
    seen = {str(r) for r in (roots or ()) if r}
    frontier = set(seen)
    for _ in range(max_hops):
        if not frontier: break
        nxt, flist = set(), sorted(frontier)
        for i in range(0, len(flist), 400):
            for (cid,) in _rows(conn, "MATCH (p:LocationNode)-[:CONTAINS]->(c:LocationNode) WHERE p.id IN $ids RETURN c.id", {"ids": flist[i:i + 400]}):
                if cid and cid not in seen: seen.add(cid); nxt.add(cid)
        frontier = nxt
    return seen


def _besieged_cids(conn, day_ord=None) -> set[str]:
    if conn is None: return set()
    try:
        from db import war_leaguer as _wl
        sieges = _wl._live_sieges(conn)
        if not sieges: return set()
        roots = {fort for _w, _d, _sg, fort in sieges} | {sg["town_loc"] for _w, _d, sg, _f in sieges if _wl.siege_stage(sg) == "town" and sg.get("town_loc")}
        lids, out = sorted(_subtree_nodes(conn, roots, 4)), set()
        for i in range(0, len(lids), 400):
            for (cid,) in _rows(conn, "MATCH (c:Character)-[:LOCATED_IN]->(l:LocationNode) WHERE l.id IN $lids AND coalesce(c.is_dead, false) = false RETURN c.id", {"lids": lids[i:i + 400]}):
                if cid: out.add(cid)
        return out
    except Exception:
        return set()


def apply_deprivation_toll(
    conn, cid: str, reason: str = "want of provisions", now_min: int = 0,
    *, hp_drop: int = 3, stress: int = 4, duration_min: int = 1440,
) -> dict:
    """Apply siege ration exhaustion / famine deprivation (0 HP = death by starvation for mortals)."""
    row = _one(conn, "MATCH (c:Character {id: $c}) RETURN coalesce(c.health, 100), coalesce(c.is_dead, false), c.hidden_traits", {"c": cid})
    if not row or bool(row[1]):
        return {"ok": False, "before": None, "health": None, "trait": None, "brink": False, "died": False}
    try:
        from db import vampire as _vamp_dep
        if _vamp_dep.is_vampire(row[2]):
            cur_v = int(row[0] if row[0] is not None else 100)
            return {"ok": False, "before": cur_v, "health": cur_v, "trait": None, "brink": False, "died": False}
    except Exception:
        pass
    before_h = int(row[0] if row[0] is not None else 100)
    new_h = max(0, before_h - max(0, int(hp_drop or 0)))
    if not now_min:
        try:
            from db import drama_engine as _de
            now_min = int(_de.now_abs(conn))
        except Exception:
            now_min = 0
    try:
        conn.execute("MATCH (c:Character {id: $c}) SET c.health = $h", {"c": cid, "h": int(new_h)})
    except Exception as exc:
        print(f"[cond] deprivation health write skipped for {cid}: {exc}")
        return {"ok": False, "before": before_h, "health": before_h, "trait": None, "brink": False, "died": False}

    detail, died = str(reason or "want of provisions").strip(), False
    if new_h <= 0:
        try:
            from db import death_engine as _de_kill, lifecycle_engine as _lc
            m = _lc._main_module()
            kres = _de_kill.kill(
                conn, cid, "starvation", at_minute=int(now_min) if now_min else None,
                locations=getattr(m, "character_locations", None) if m else None,
                blocked=set(getattr(m, "active_parley_members", None) or []) if m else set(),
            )
            died = bool(kres) and not bool(kres.get("deferred"))
        except Exception as exc:
            print(f"[cond] starvation kill skipped for {cid}: {exc}")

    if not died:
        if int(stress or 0) > 0:
            try:
                from db import affect as _aff
                _aff.feel(conn, cid, stress=int(stress), now_min=int(now_min), tag="deprivation", why=detail)
            except Exception as exc:
                print(f"[cond] deprivation stress skipped for {cid}: {exc}")
        try:
            from db import temp_traits_engine as _tte
            _tte.add_temp_trait(conn, cid, "Starving", duration_minutes=max(60, int(duration_min or 1440)),
                                now_min=int(now_min), source="deprivation", severity=1.0, detail=detail)
        except Exception as exc:
            print(f"[cond] deprivation card skipped for {cid}: {exc}")
    return {"ok": True, "before": before_h, "health": new_h, "trait": None if died else "Starving",
            "reason": detail, "brink": bool(1 <= new_h <= 10), "died": died}


_DEP_PASS_MEMO: dict[int, int] = {}


def deprivation_pass(conn, day_ord, now_min: int = 0) -> dict:
    """Cursor-guarded daily deprivation toll (replays missed days up to 30d) for starving sieges, true shortfalls, and famine counties."""
    configure(conn)
    d_ord = int(day_ord or 0)
    if conn is None or d_ord <= 0:
        return {"day": d_ord, "days": 0, "skipped": True, "affected": 0, "brink": 0, "died": 0}
    try:
        r = _one(conn, "MATCH (g:GameState) RETURN g.deprivation_pass_day")
        stored = int(r[0] or 0) if r else None
    except Exception:
        stored = None
    prev_d = stored if stored is not None else int(_DEP_PASS_MEMO.get(id(conn)) or 0)
    if prev_d >= d_ord:
        return {"day": d_ord, "days": 0, "skipped": True, "affected": 0, "brink": 0, "died": 0}
    if stored is None:
        _DEP_PASS_MEMO[id(conn)] = d_ord
    else:
        try: conn.execute("MATCH (g:GameState) SET g.deprivation_pass_day = $d", {"d": d_ord})
        except Exception as exc: print(f"[cond] deprivation cursor write skipped: {exc}")

    start_d = d_ord if prev_d <= 0 else max(prev_d + 1, d_ord - 30)
    econ_st, siege_cut = {}, set()
    try:
        from db import econ as _econ, econ_catalog as _ec
        econ_st = _econ.load(conn) or {}
        siege_cut = set(econ_st.get("siege_cut") or ())
    except Exception as exc:
        _econ = _ec = None
        print(f"[cond] deprivation econ load skipped: {exc}")

    shortfalls = {}
    try:
        from db import finance_engine as _fe
        shortfalls = (_fe._load_state(conn) or {}).get("barn_shortfall") or {}
    except Exception as exc:
        print(f"[cond] deprivation shortfall scan skipped: {exc}")

    travelling = set()
    try:
        import tick_engine as _te
        from db.journey_runtime import travelling_cids
        if getattr(_te, "_conn", None) is conn: travelling = set(travelling_cids(_te._load_journeys(hydrate=False)))
    except Exception:
        pass
    try:
        from db import needs as _nd
        span_on = bool(getattr(_nd, "SPAN_SUSPEND", False))
    except Exception: span_on = False
    from db import vampire as _vamp_p, war_engine as _we_dp

    affected = brink = died = 0
    days_run = 0
    for d in range(start_d, d_ord + 1):
        days_run += 1
        loc_toll, fed_siege_forts, extra_cids = {}, set(), {}
        def _put(lids, toll):
            for lid in lids:
                prev = loc_toll.get(lid)
                if prev is None or (toll[0], toll[1]) > (prev[0], prev[1]): loc_toll[lid] = toll

        try:
            from db import war_leaguer as _wl
            ward_fort = _wl.ward_of(conn)
            pid, _pt = _wl.we._player_and_titles(conn)
            ploc = _wl._player_loc_now(conn, pid) if (pid and ward_fort) else None
            for _w, _det, sg, fort in _wl._live_sieges(conn):
                if d < int(sg.get("invest_day") or d): continue
                info = besieged_at_safe(conn, fort, d)
                if not info: continue
                if info.get("larder_empty") or int(info.get("days_left") or 0) <= 0:
                    toll = (3, 5, "siege larder empty", True)
                elif str(info.get("ration_tier") or "full") == "scraping":
                    toll = (1, 3, "scraping siege rations", False)
                else:
                    fed_siege_forts.add(fort); continue
                roots = {fort} | ({sg["town_loc"]} if info.get("stage") == "town" and sg.get("town_loc") else set())
                _put(_subtree_nodes(conn, roots, 4), toll)
                if pid and ward_fort == fort and ploc and ploc == _wl._bailey_node(conn, fort):
                    extra_cids[pid] = toll
        except Exception as exc:
            print(f"[cond] deprivation siege scan skipped: {exc}")

        if _econ is not None and _ec is not None:
            for fid, spd in sorted(shortfalls.items()):
                if int(spd or 0) <= 0 or _econ.barn_food_pd(econ_st, fid) > 0: continue
                cty_f = _we_dp._county_of(conn, fid)
                c_band = _econ.band_of(econ_st, cty_f) if cty_f else _ec.BAND_ENOUGH
                c_empty = bool(cty_f and _econ.food_pd((econ_st.get("counties") or {}).get(cty_f, {}).get("stock") or {}) <= 0)
                if (besieged_at_safe(conn, fid, d) is not None or (cty_f and cty_f in siege_cut)
                        or c_band in (_ec.BAND_DEARTH, _ec.BAND_FAMINE) or c_empty):
                    _put(_subtree_nodes(conn, (fid,), 4), (2, 4, "castle larder shortfall", True))
            for cty in sorted(econ_st.get("counties") or ()):
                if _econ.band_of(econ_st, cty) != _ec.BAND_FAMINE: continue
                toll = (2, 4, "famine in the county", True)
                _put((cty,), toll)
                f_roots = {
                    cid for cid, ctype in _rows(conn, "MATCH (:LocationNode {id: $c})-[:CONTAINS]->(n:LocationNode) RETURN n.id, n.type", {"c": cty})
                    if not (ctype == "Fortification" and (cid in fed_siege_forts or _econ.barn_food_pd(econ_st, cid) > 0))
                }
                if f_roots: _put(_subtree_nodes(conn, f_roots, 4), toll)

        if not loc_toll and not extra_cids:
            continue
        by_cid, lids = {}, sorted(loc_toll)
        for i in range(0, len(lids), 400):
            for cid, lid, dob, vis, hid, phys in _rows(
                conn, "MATCH (c:Character)-[:LOCATED_IN]->(l:LocationNode) WHERE l.id IN $lids AND coalesce(c.is_dead, false) = false "
                      "RETURN c.id, l.id, c.dob, coalesce(c.visible_traits, []), coalesce(c.hidden_traits, []), coalesce(c.physical_traits, []) ORDER BY c.id",
                {"lids": lids[i:i + 400]},
            ):
                if not cid or cid in travelling: continue
                toll = loc_toll[lid]
                if cid not in by_cid or (toll[0], toll[1]) > (by_cid[cid][0][0], by_cid[cid][0][1]):
                    by_cid[cid] = (toll, dob, list(vis or []), list(hid or []), list(phys or []))
        for cid, toll in extra_cids.items():
            if cid not in travelling and (cid not in by_cid or (toll[0], toll[1]) > (by_cid[cid][0][0], by_cid[cid][0][1])):
                er = _one(conn, "MATCH (c:Character {id: $c}) WHERE coalesce(c.is_dead, false) = false "
                                "RETURN c.dob, coalesce(c.visible_traits, []), coalesce(c.hidden_traits, []), coalesce(c.physical_traits, [])", {"c": cid})
                if er: by_cid[cid] = (toll, er[0], list(er[1] or []), list(er[2] or []), list(er[3] or []))

        eff_now = int(now_min) if (now_min and d == d_ord) else (d * 1440 + 6 * 60)
        for cid in sorted(by_cid):
            toll, dob, vis, hid, phys = by_cid[cid]
            if _vamp_p.is_vampire(hid): continue
            hp_drop, stress_amt, reason, vuln_bonus = toll
            if vuln_bonus:
                age = _age_on(dob, d)
                if "Frail" in (set(vis) | set(hid) | set(phys)) or age < 5 or age >= 70: hp_drop += 1
            res = apply_deprivation_toll(conn, cid, reason=reason, now_min=eff_now, hp_drop=hp_drop,
                                         stress=(0 if span_on else stress_amt), duration_min=1440)
            if res.get("ok"):
                affected += 1; brink += int(bool(res.get("brink"))); died += int(bool(res.get("died")))
    return {"day": d_ord, "days": days_run, "skipped": False, "affected": affected, "brink": brink, "died": died}


def self_line(conds) -> str:
    if not conds:
        return ""
    parts = []
    for entry in conds:
        if not isinstance(entry, dict):
            continue
        sname = sev_name(entry)
        detail = str(entry.get("detail") or "").strip()
        cond = entry.get("cond") if isinstance(entry.get("cond"), dict) else {}
        piece = f"{sname} ({detail})" if (detail and detail != sname) else sname
        if int(cond.get("treated_until") or 0) > 0:
            piece += ", tended by a physician"
        parts.append(piece)
    if not parts:
        return ""
    return "You are " + "; ".join(parts) + "."
