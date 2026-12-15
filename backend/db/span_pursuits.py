"""
Pursuit mechanics, beat resolution, home deed rolls, memories, and chronicle
assembly for The Span (Phase 2B).

All pursuit specifications, band thresholds, beat schedules, regard weights,
chronicle line templates, chronicle LLM prompts, home deed constants, and
memory templates are imported directly from `db.span_tables`.
"""

import datetime
import json
import zlib
from typing import Any, Dict, List, Optional, Tuple

from db.span_tables import (
    ATTRACTION_WEIGHT,
    BAND_COLUMN,
    BAND_DISASTER,
    BAND_FAILURE,
    BAND_MIXED,
    BAND_SUCCESS,
    BAND_TRIUMPH,
    BANDS,
    CHRONICLE_CALL,
    CHRONICLE_HOUSE,
    CHRONICLE_LORD,
    CHRONICLE_SYS,
    DISASTER_MARGIN,
    EDGE_SPAN_CAP,
    HOME_MAX_PER_NIGHT,
    LORD_FAMILY,
    LORD_LABELS,
    LORD_PURSUITS,
    MEMORIES,
    LORD_SELF_MEMORIES,
    MIXED_MARGIN,
    MIXED_MULT,
    NO_COUNTERPART_SKILL,
    NPC_PURSUITS,
    PURSUITS,
    REGARD_WEIGHTS,
    RISK_LINES,
    TRIUMPH_MARGIN,
    TRIUMPH_MULT,
    band_of,
    beat_days,
    beat_scale,
    scaled,
    slots_for,
)

# Alias kept for callers that reference `beats(days)` or `PURSUIT_SPECS`.
# Beats fire on `span_tables.beat_days(days)` only; a span stopped before its
# first beat resolves nothing.
beats = beat_days
PURSUIT_SPECS = PURSUITS

# Fixed small integer importance for span pursuit MemoryNodes (plans/the-span.md §F).
SPAN_MEMORY_IMPORTANCE = 5

_STAT_TO_EDGE_TABLE = {
    "opinion": "OPINION_OF",
    "trust": "TRUST_OF",
    "fear": "FEAR_OF",
    "attraction": "ATTRACTION_TO",
    "esteem": "ESTEEM_OF",
}

_TARGETED_LORD_PURSUITS = frozenset({"befriend", "win_favour", "flirt", "undermine"})
_TARGETED_ALL_PURSUITS = frozenset({
    "befriend",
    "win_favour",
    "flirt",
    "flirt_at_lord",
    "court",
    "undermine",
    "proselytise",      # CONVERSION V4b: unknown to resolve_beat (a skipped beat) until span_tables has its entry
    "try_for_baby",     # a dead / absent partner skips the beat
    "be_intimate",
})
_ROMANCE_PURSUITS = frozenset({"flirt", "flirt_at_lord", "court"})
_BABY_PURSUITS = frozenset({"try_for_baby", "be_intimate"})


# ---------------------------------------------------------------------------
# Deterministic hash PRNG & Kuzu row helpers
# ---------------------------------------------------------------------------

def h01(key: str) -> float:
    """Deterministic uniform [0, 1) float from a string key via CRC32."""
    return (zlib.crc32(str(key).encode("utf-8")) % 100_000) / 100_000.0


def _one(conn, q: str, params: Optional[dict] = None):
    res = conn.execute(q, params or {})
    return res.get_next() if res.has_next() else None


def _rows(conn, q: str, params: Optional[dict] = None) -> list:
    res = conn.execute(q, params or {})
    out = []
    while res.has_next():
        out.append(res.get_next())
    return out


def _player_id(conn) -> str:
    """Return the player Character id (ordered deterministically before LIMIT 1)."""
    try:
        row = _one(
            conn,
            "MATCH (c:Character) WHERE 'Player' IN c.roles "
            "RETURN c.id ORDER BY c.id LIMIT 1",
        )
        return str(row[0]) if (row and row[0]) else ""
    except Exception as exc:
        print(f"[span] _player_id skipped: {exc}")
        return ""


# ---------------------------------------------------------------------------
# Child & romance safety fence
# ---------------------------------------------------------------------------

def _age_of_cid(conn, cid: str) -> Optional[int]:
    """A soul's age in whole years on the game date, from Character.dob and
    GameState.current_date; None when either is missing (the fence then holds)."""
    row = _one(
        conn,
        "MATCH (c:Character {id: $c}), (g:GameState) "
        "RETURN c.dob, g.current_date ORDER BY c.id LIMIT 1",
        {"c": cid},
    )
    if not row or row[0] is None or row[1] is None:
        return None
    dob, today = row[0], row[1]
    return today.year - dob.year - ((today.month, today.day) < (dob.month, dob.day))


def _fenced_age(conn, cid: str) -> bool:
    """True when cid is a minor OR when cid's age cannot be determined.

    Fail-closed child safety fence: if dob is missing, unparseable, or the
    soul is missing, treat as fenced so romance/flirt/court/affair never
    touches an unknown-age soul.
    """
    if not cid:
        return True
    try:
        from db import ages
        age = _age_of_cid(conn, cid)
        if age is None:
            return True
        return bool(ages.is_romance_minor(int(age)))
    except Exception as exc:
        print(f"[span] _fenced_age({cid}) skipped: {exc}")
        return True


def _romance_blocked(conn, a_cid: str, b_cid: str) -> bool:
    """True if romance/flirt/court is barred between `a_cid` and `b_cid`."""
    if not a_cid or not b_cid or a_cid == b_cid:
        return True
    if _fenced_age(conn, a_cid) or _fenced_age(conn, b_cid):
        return True
    try:
        from db import contact_engine
        return bool(contact_engine.romance_barred(conn, a_cid, b_cid))
    except Exception as exc:
        print(f"[span] _romance_blocked({a_cid}, {b_cid}) skipped: {exc}")
        return True


# ---------------------------------------------------------------------------
# Location, household, and name-mask helpers
# ---------------------------------------------------------------------------

def _char_info(conn, cid: str) -> Optional[dict]:
    if not cid:
        return None
    try:
        row = _one(
            conn,
            "MATCH (c:Character {id: $cid}) "
            "RETURN c.id, c.name, c.roles, c.gender, c.dob, "
            "coalesce(c.is_dead, false), coalesce(c.is_noble, false), "
            "coalesce(c.gold, 0), coalesce(c.piety, 0), "
            "coalesce(c.stress, 0), coalesce(c.health, 100), "
            "coalesce(c.council_of, '') "
            "ORDER BY c.id LIMIT 1",
            {"cid": cid},
        )
        if not row:
            return None
        return {
            "id": str(row[0] or ""),
            "name": str(row[1] or ""),
            "roles": list(row[2] or []),
            "gender": str(row[3] or ""),
            "dob": str(row[4] or ""),
            "is_dead": bool(row[5]),
            "is_noble": bool(row[6]),
            "gold": int(row[7] or 0),
            "piety": int(row[8] or 0),
            "stress": int(row[9] or 0),
            "health": int(row[10] if row[10] is not None else 100),
            "council_of": str(row[11] or ""),
        }
    except Exception as exc:
        print(f"[span] _char_info({cid}) skipped: {exc}")
        return None


def _lord_fort_id(conn, pid: str) -> Optional[str]:
    if not pid:
        return None
    try:
        from db import span_engine
        # _fort_here: HIS befriend/flirt targets are the castle he stands in (user 11-05)
        return span_engine._fort_here(conn, pid)
    except Exception as exc:
        print(f"[span] _lord_fort_id({pid}) skipped: {exc}")
        return None


def _fort_souls(conn, fort_id: str) -> List[str]:
    """All living Character ids located in `fort_id` or inside it via CONTAINS."""
    if not fort_id:
        return []
    seen = set()
    try:
        for (cid,) in _rows(
            conn,
            "MATCH (c:Character)-[:LOCATED_IN]->(f:LocationNode {id: $fid}) "
            "WHERE coalesce(c.is_dead, false) = false "
            "RETURN c.id ORDER BY c.id",
            {"fid": fort_id},
        ):
            if cid:
                seen.add(str(cid))
        for (cid,) in _rows(
            conn,
            "MATCH (f:LocationNode {id: $fid})-[:CONTAINS]->(s:LocationNode)"
            "<-[:LOCATED_IN]-(c:Character) "
            "WHERE coalesce(c.is_dead, false) = false "
            "RETURN c.id ORDER BY c.id",
            {"fid": fort_id},
        ):
            if cid:
                seen.add(str(cid))
        for (cid,) in _rows(
            conn,
            "MATCH (f:LocationNode {id: $fid})-[:CONTAINS]->(:LocationNode)"
            "-[:CONTAINS]->(r:LocationNode)<-[:LOCATED_IN]-(c:Character) "
            "WHERE coalesce(c.is_dead, false) = false "
            "RETURN c.id ORDER BY c.id",
            {"fid": fort_id},
        ):
            if cid:
                seen.add(str(cid))
    except Exception as exc:
        print(f"[span] _fort_souls({fort_id}) skipped: {exc}")
    return sorted(seen)


def _titles_of(conn, cid: str) -> List[str]:
    if not cid:
        return []
    try:
        return [
            str(r[0])
            for r in _rows(
                conn,
                "MATCH (c:Character {id: $cid})-[:HOLDS_TITLE]->(t:TitleNode) "
                "RETURN t.id ORDER BY t.id",
                {"cid": cid},
            )
            if r and r[0]
        ]
    except Exception as exc:
        print(f"[span] _titles_of({cid}) skipped: {exc}")
        return []


def _family_ids_of(conn, pid: str) -> set:
    if not pid:
        return set()
    out = set()
    try:
        for (k,) in _rows(
            conn,
            "MATCH (p:Character {id: $pid})-[:IS_PARENT_OF|IS_CHILD_OF|MARRIED_TO]-(k:Character) "
            "RETURN DISTINCT k.id ORDER BY k.id",
            {"pid": pid},
        ):
            if k:
                out.add(str(k))
    except Exception as exc:
        print(f"[span] _family_ids_of({pid}) skipped: {exc}")
    return out


def _lord_perceived_name(
    conn,
    pid: str,
    cid: str,
    *,
    fam_ids: Optional[set] = None,
) -> str:
    """Return `cid`'s name as perceived by the lord (`pid`) via `name_knowledge`."""
    info = _char_info(conn, cid)
    if not info:
        return "someone"
    if not pid or pid == cid:
        return info["name"] or "someone"
    try:
        from db import ages, name_knowledge
        age = _age_of_cid(conn, cid)
        fids = fam_ids if fam_ids is not None else _family_ids_of(conn, pid)
        titles = _titles_of(conn, cid)
        p = name_knowledge.perceived_npc(
            conn,
            pid,
            cid,
            info["name"],
            roles=info["roles"],
            gender=info["gender"],
            age=age,
            known=None,
            fam_ids=fids,
            is_noble=info["is_noble"],
            titles=titles,
        )
        return str(p.get("name") or info["name"] or "someone")
    except Exception as exc:
        print(f"[span] _lord_perceived_name({cid}) skipped: {exc}")
        return info["name"] or "someone"


def _known_fort_souls_for_lord(conn, pid: str, fort_id: Optional[str] = None) -> List[str]:
    """Return living non-player souls at the lord's fort eligible for targeting."""
    if not fort_id:
        fort_id = _lord_fort_id(conn, pid)
    if not fort_id:
        return []
    fort_cids = [c for c in _fort_souls(conn, fort_id) if c != pid]
    if not fort_cids:
        return []

    # KNOWN BY NAME, as the window promises ('Only those you know by name are listed') and
    # plans/the-span-texts.md D asks. Merely met is not enough: an `or` with every non-placeholder
    # soul let the whole fort through as 'A guard', 'A noble lady'... (user 11-03).
    met_or_known = set()
    try:
        for (cid,) in _rows(
            conn,
            "MATCH (p:Character {id: $pid})-[:KNOWS_NAME]->(c:Character) "
            "WHERE coalesce(c.is_dead, false) = false "
            "RETURN DISTINCT c.id ORDER BY c.id",
            {"pid": pid},
        ):
            if cid:
                met_or_known.add(str(cid))
    except Exception as exc:
        print(f"[span] _known_fort_souls KNOWS_NAME skipped: {exc}")

    met_or_known |= _family_ids_of(conn, pid)

    non_placeholder = set()
    try:
        for (cid,) in _rows(
            conn,
            "MATCH (c:Character) "
            "WHERE c.id IN $ids AND coalesce(c.is_placeholder, false) = false "
            "RETURN c.id ORDER BY c.id",
            {"ids": list(fort_cids)},
        ):
            if cid:
                non_placeholder.add(str(cid))
    except Exception as exc:
        print(f"[span] _known_fort_souls non_placeholder skipped: {exc}")
        non_placeholder = set(fort_cids)

    return [c for c in fort_cids if c in non_placeholder and c in met_or_known]


def _known_rulers_for_lord(conn, pid: str) -> List[str]:
    """Return living rulers (`HOLDS_TITLE`) known to `pid`."""
    if not pid:
        return []
    out = set()
    try:
        for (cid,) in _rows(
            conn,
            "MATCH (c:Character)-[:HOLDS_TITLE]->(:TitleNode) "
            "WHERE coalesce(c.is_dead, false) = false AND c.id <> $pid "
            "RETURN DISTINCT c.id ORDER BY c.id",
            {"pid": pid},
        ):
            if cid:
                out.add(str(cid))
    except Exception as exc:
        print(f"[span] _known_rulers_for_lord({pid}) skipped: {exc}")
    return sorted(out)


# ---------------------------------------------------------------------------
# Contest math (via officer_missions.contest_terms and span_tables)
# ---------------------------------------------------------------------------

def _actual_pursuit_id(
    pursuit_id: str,
    actor: str,
    target: Optional[str],
    lord_id: Optional[str],
) -> str:
    if pursuit_id == "flirt" and lord_id and actor != lord_id and target == lord_id:
        return "flirt_at_lord"
    return pursuit_id


def contest_for_pursuit(
    conn,
    actor: str,
    pursuit_id: str,
    target: Optional[str] = None,
    lord_id: Optional[str] = None,
) -> Tuple[float, dict]:
    """Compute `(p, terms)` for `actor` running `pursuit_id` using `span_tables`.

    Regard terms (`REGARD_WEIGHTS`, + `ATTRACTION_WEIGHT` when `spec["attraction"]`
    is True) apply whenever the pursuit has a target soul (the target's regard
    of the actor), regardless of `vs`. `vs` chooses only the skill counterpart:
      - None -> NO_COUNTERPART_SKILL
      - "target" -> the target's same skill
      - "lord_regard" -> no skill contest (skill=None)
    """
    actual_id = _actual_pursuit_id(pursuit_id, actor, target, lord_id)
    spec = PURSUITS.get(actual_id) or PURSUITS.get(pursuit_id)
    if not spec or spec.get("base") is None:
        return 1.0, {"base": 1.0, "skill": 0.0}

    base = float(spec["base"])
    skill = spec.get("skill")
    vs = spec.get("vs")

    target_soul = str(
        target or (lord_id if vs == "lord_regard" else "") or ""
    ).strip()
    if target_soul:
        regard_terms: Dict[str, float] = dict(REGARD_WEIGHTS)
        if spec.get("attraction"):
            regard_terms["attraction"] = ATTRACTION_WEIGHT
        reg_target: Optional[str] = target_soul
    else:
        regard_terms = {}
        reg_target = ""

    if vs == "target":
        cp: Any = str(target or "")
        eff_skill: Optional[str] = skill
    elif vs == "lord_regard":
        cp = NO_COUNTERPART_SKILL
        eff_skill = None
    else:
        cp = NO_COUNTERPART_SKILL
        eff_skill = skill

    try:
        from db import officer_missions
        return officer_missions.contest_terms(
            conn,
            actor,
            cp,
            eff_skill,
            base,
            regard_terms,
            None,
            lord=lord_id,
            target=reg_target,
        )
    except Exception as exc:
        print(f"[span] contest_for_pursuit({actor}, {actual_id}) skipped: {exc}")
        return base, {"base": base, "skill": 0.0}


def _cost_word_for_pursuit(pur_id: str) -> str:
    spec = PURSUITS.get(pur_id) or {}
    pence = int(
        spec.get("lord_gift_pence_per_beat")
        or spec.get("gold_pence_per_beat")
        or 0
    )
    if pence <= 0:
        return ""
    try:
        from db import finance_model
        return f"{finance_model.fmt_lsd(pence)} / beat"
    except Exception as exc:
        print(f"[span] _cost_word_for_pursuit({pur_id}) skipped: {exc}")
        shillings = pence // 12
        return f"{shillings}s / beat"


# ---------------------------------------------------------------------------
# Lord menu & slot validation
# ---------------------------------------------------------------------------

def _pick_target(
    conn,
    actor: str,
    pursuit_id: str,
    candidates: List[str],
    seed_key: str = "",
) -> str:
    """Filter eligible targets for `actor` running `pursuit_id` (excluding
    `_romance_blocked(conn, actor, c)` for flirt/court) and return one keyed pick."""
    if not actor or not candidates:
        return ""
    is_rom = pursuit_id in _ROMANCE_PURSUITS
    if is_rom and _fenced_age(conn, actor):
        return ""
    elig: List[str] = []
    for c in candidates:
        if not c or c == actor:
            continue
        c_info = _char_info(conn, c)
        if not c_info or c_info["is_dead"]:
            continue
        if is_rom and _romance_blocked(conn, actor, c):
            continue
        elig.append(c)
    if not elig:
        return ""
    if not seed_key:
        return elig[0]
    ranked = sorted(elig, key=lambda c: (h01(f"{seed_key}|target|{c}"), c))
    return ranked[0]


_WHY_SKILL = {"diplomacy": "tongue", "intrigue": "cunning", "martial": "arm"}
_WHY_MIN = 0.03


def _why_phrase(terms: dict, name: str, skill: Optional[str], p: Optional[float] = None) -> str:
    """The single biggest pull on the odds against one soul, as a fixed phrase ("" when no
    term is larger than 0.03). `name` is the perceived name the chip shows - never a real one.
    With `p`, the pull must agree with the odds word: below an even chance only what drags
    them down, from 'likely' up only what lifts them ('a forlorn hope - she thinks well of
    you' contradicted itself, Argon 11-03); an even chance may show either."""
    sign = 0
    if p is not None:
        sign = -1 if p < 0.45 else (1 if p >= 0.55 else 0)
    best_k, best_v = "", 0.0
    for k in ("attraction", "opinion", "trust", "esteem", "fear", "skill"):
        try:
            v = float((terms or {}).get(k) or 0.0)
        except (TypeError, ValueError):
            continue
        if sign and (v * sign) <= 0:
            continue
        if abs(v) > abs(best_v):
            best_k, best_v = k, v
    if not best_k or abs(best_v) <= _WHY_MIN:
        return ""
    n = name or "they"
    if best_k == "skill":
        organ = _WHY_SKILL.get(skill or "", "tongue")
        return (f"your {organ} is not the equal of it" if best_v < 0
                else f"your {organ} serves you well")
    neg = {"attraction": "is not drawn to you", "opinion": "thinks ill of you",
           "trust": "does not trust you", "esteem": "holds you cheap"}
    pos = {"attraction": "is drawn to you", "opinion": "thinks well of you",
           "trust": "trusts you", "esteem": "esteems you", "fear": "fears you"}
    if best_v < 0:
        if best_k not in neg:
            return ""     # fear below zero is not a pull the player can read
        return f"{n} {neg[best_k]}"
    return f"{n} {pos[best_k]}"


# ---------------------------------------------------------------------------
# The baby pursuits (user 11-05): "try for a baby" and "be intimate"
# ---------------------------------------------------------------------------

def baby_partners(conn, pid: str) -> List[str]:
    """The lord's living spouses, lovers and concubines (ids, sorted): the souls he may lie with.
    Each bond is read from either side. Placeholders and the dead are left out."""
    out = set()
    queries = (
        "MATCH (a:Character {id: $p})-[:MARRIED_TO]-(b:Character) RETURN DISTINCT b.id",
        "MATCH (a:Character {id: $p})-[:IS_LOVER]-(b:Character) RETURN DISTINCT b.id",
        "MATCH (a:Character {id: $p})-[:CONCUBINE_OF]-(b:Character) RETURN DISTINCT b.id",
    )
    for q in queries:
        try:
            for (cid,) in _rows(conn, q, {"p": pid}):
                if cid and str(cid) != pid:
                    out.add(str(cid))
        except Exception as exc:
            print(f"[span] baby_partners query skipped: {exc}")
    keep = []
    for cid in sorted(out):
        info = _char_info(conn, cid)
        if not info or info["is_dead"]:
            continue
        try:
            row = _one(conn, "MATCH (c:Character {id: $c}) "
                             "RETURN coalesce(c.is_placeholder, false)", {"c": cid})
            if row and row[0]:
                continue
        except Exception:
            pass
        keep.append(cid)
    return keep


def _opposite_sex(conn, a: str, b: str) -> bool:
    ia, ib = _char_info(conn, a), _char_info(conn, b)
    if not ia or not ib:
        return False
    return {ia["gender"], ib["gender"]} == {"Male", "Female"}


def baby_targets(conn, pid: str, pur_id: str, fort_cids: Optional[List[str]] = None) -> List[str]:
    """Who the lord may aim `pur_id` (try_for_baby | be_intimate) at: his partners (spouse, lover,
    concubine) who are in his known hall and not barred by age; for try_for_baby of the OPPOSITE sex
    only (be_intimate: either; a same-sex pair simply cannot conceive)."""
    spec = (PURSUITS.get(pur_id) or {}).get("baby") or {}
    if fort_cids is None:
        fort_cids = _known_fort_souls_for_lord(conn, pid)
    here = set(fort_cids or ())
    out = []
    for cid in baby_partners(conn, pid):
        if cid not in here or _romance_blocked(conn, pid, cid):
            continue
        if spec.get("opposite_sex") and not _opposite_sex(conn, pid, cid):
            continue
        out.append(cid)
    return out


def _has_prisoner_edge(conn, cid: str) -> bool:
    """True when `cid` currently holds a PRISONER_OF edge (locked in a cell)."""
    if not cid:
        return False
    try:
        row = _one(
            conn,
            "MATCH (c:Character {id: $cid})-[:PRISONER_OF]->() RETURN count(*)",
            {"cid": cid},
        )
        return bool(row and int(row[0] or 0) > 0)
    except Exception:
        return False


def _player_known_pregnant(conn, pid: str) -> bool:
    """True when female player `pid` has pregnant_due set and days_gone >= 45."""
    try:
        row = _one(
            conn,
            "MATCH (c:Character {id: $id}), (g:GameState) "
            "RETURN c.gender, c.pregnant_due, c.pregnant_since, g.current_date "
            "ORDER BY c.id LIMIT 1",
            {"id": pid},
        )
        if not row or (row[0] or "") != "Female" or not row[1]:
            return False
        due, since, today = row[1], row[2], row[3]
        day_ord = today.toordinal() if today else (due.toordinal() - 270)
        since_ord = since.toordinal() if since else (due.toordinal() - 270)
        return max(0, day_ord - since_ord) >= 45
    except Exception:
        return False


def _baby_no_roll_reason(conn, lord: str, partner: str, day_ord: int) -> str:
    """Why a baby beat cannot conceive ('' when it can roll): the debug line's reason."""
    from db import lifecycle_engine as lc
    rows = _rows(conn, "MATCH (c:Character) WHERE c.id IN [$a, $b] "
                       "RETURN c.id, c.gender, c.dob, c.pregnant_due",
                 {"a": lord, "b": partner})
    if len(rows) != 2:
        return "not found"
    women = [r for r in rows if (r[1] or "") == "Female"]
    if len(women) != 1:
        return "no child can come of this pair"
    mother = women[0]
    if mother[3]:
        return "she is already with child"
    if not mother[2]:
        return "age unknown"
    age = lc._age_on(mother[2], day_ord)
    if not (lc.WIFE_MIN_AGE <= age <= lc.WIFE_MAX_AGE):
        return "past (or short of) the years of bearing"
    return ""


def _resolve_baby_beat(conn, span: dict, actor: str, pur_id: str, slot_key, beat_int: int,
                       target_id: str, spec: dict, lord_id: str) -> dict:
    """One beat of try_for_baby / be_intimate: ONE keyed conception roll for the pair through
    lifecycle_engine.attempt_conception (the span's first beat at `first`, every later one at
    `later`, times the pursuit's factor). A conception ends the rolling for the pair. No skill
    contest and no regard effects: the act is always a 'success'."""
    from db import lifecycle_engine as lc
    span_id = str(span.get("id") or "sp_0")
    days = max(1, int(span.get("days") or 7))
    start_day = int(span.get("start_day") or 0)
    day_ord = start_day + beat_int
    baby = spec.get("baby") or {}
    due = beat_days(days)
    first = bool(due) and beat_int == due[0]
    p = float(baby.get("first" if first else "later") or 0.0) * float(baby.get("factor") or 1.0)
    conceived = ""
    reason = ""
    # a conception earlier in THIS span (either baby pursuit) ends the rolling for the pair
    for prev in span.get("beat_log") or []:
        if (isinstance(prev, dict) and prev.get("baby") and prev.get("conceived")
                and prev.get("target") == target_id):
            reason = "a child is already got"
            break
    if not reason:
        reason = _baby_no_roll_reason(conn, lord_id or actor, target_id, day_ord)
    if not reason:
        key = f"spanbaby|{span_id}|{beat_int}|{pur_id}|{lord_id or actor}|{target_id}"
        got = lc.attempt_conception(conn, lord_id or actor, target_id, day_ord, p, key,
                                    allow_player=True)
        conceived = str(got or "")
    # Stamp last_intimacy_min and clear Frustrated on both partners so Span intimacy
    # keeps Lustful souls settled (matches live intimacy in handshake.py).
    intim_min = int(day_ord) * 1440 + 480
    for icid in (actor, target_id):
        if not icid:
            continue
        try:
            conn.execute("MATCH (c:Character {id: $cid}) SET c.last_intimacy_min = $now",
                         {"cid": icid, "now": intim_min})
            from db import temp_traits_engine as _tte
            if hasattr(_tte, "remove_temp_trait"):
                _tte.remove_temp_trait(conn, icid, "Frustrated")
        except Exception as exc:
            print(f"[span] intimacy stamp ({icid}) skipped: {exc}")
    try:
        from db import endeavours as _end
        _end.mark_full(None, actor, _end.week_of(day_ord), "play_social", conn=conn)
    except Exception:
        pass
    print(f"[span] baby beat {pur_id} {actor} -> {target_id}: p={round(p, 4)} "
          f"{'conceived' if conceived else (reason or 'no child')}")
    rec = {
        "actor": actor,
        "actor_is_lord": True,
        "regard": [],
        "pair": [],
        "slot": slot_key,
        "pursuit": pur_id,
        "actual_pursuit": pur_id,
        "target": target_id,
        "beat": beat_int,
        "day": day_ord,
        "p": round(p, 4),
        "die": 0.0,
        "band": BAND_SUCCESS,
        "terms": {"base": 1.0, "skill": 0.0},
        "effects": {},
        "companions": [],
        "line": "",
        "visible_to_lord": False,
        "skipped": False,
        "baby": True,
        "first_beat": first,
        "conceived": conceived,
        "no_roll": reason,
    }
    line, visible = _chronicle_line_for_beat(conn, lord_id, actor, pur_id, target_id, BAND_SUCCESS)
    rec["line"], rec["visible_to_lord"] = line, visible
    span.setdefault("beat_log", []).append(rec)
    return rec


def chronicle_conceptions(conn, span: dict) -> List[dict]:
    """DEBUG only: [{partner, partner_name (as the lord knows them), pursuit, beat, p, conceived,
    no_roll}], one per baby beat, in order; at most 20."""
    lord_id = str(span.get("lord_id") or span.get("pid") or "")
    try:
        fam_ids = _family_ids_of(conn, lord_id) if lord_id else None
    except Exception:
        fam_ids = None
    out = []
    for rec in span.get("beat_log") or []:
        if not isinstance(rec, dict) or rec.get("skipped") or not rec.get("baby"):
            continue
        t = str(rec.get("target") or "")
        try:
            nm = _lord_perceived_name(conn, lord_id, t, fam_ids=fam_ids)
        except Exception:
            nm = "someone"
        out.append({"partner": t, "partner_name": nm, "pursuit": str(rec.get("pursuit") or ""),
                    "beat": int(rec.get("beat") or 0), "p": float(rec.get("p") or 0.0),
                    "conceived": bool(rec.get("conceived")),
                    "no_roll": str(rec.get("no_roll") or "")})
    return out[:20]


def lord_menu(conn, pid: str, span_days: Any = None) -> List[dict]:
    """Build the lord's pursuit menu in the exact order of `LORD_PURSUITS`.

    Each entry has:
      `{"id", "label": LORD_LABELS[id], "family": LORD_FAMILY[id],
        "targets": [{"id", "name"}...], "odds_word": officer_missions.odds_word(p),
        "cost_word"}`
    Pursuits that require a target when the lord has none still appear with
    `"targets": []` and `"unavailable": "<plain reason>"`.
    """
    from db import officer_missions

    fort_id = _lord_fort_id(conn, pid)
    fort_cids = _known_fort_souls_for_lord(conn, pid, fort_id)
    ruler_cids = _known_rulers_for_lord(conn, pid)
    fam_ids = _family_ids_of(conn, pid)
    # 'Only those you know by name are listed': every ruler in the world came through here as
    # 'A count', 'A countess' (Argon 11-03), and a masked soul (V9) is no name at all
    try:
        from db import name_knowledge as _nk
        _named = _nk.named_set(conn, pid)
        if _named is not None:
            _named = set(_named) | set(fam_ids or ())
            ruler_cids = [c for c in ruler_cids if c in _named]
            fort_cids = [c for c in fort_cids if not _nk.is_masked(pid, c)]
    except Exception as exc:
        print(f"[span] lord_menu name filter skipped: {exc}")

    # Precompute masked names for candidate targets
    all_candidate_ids = list(dict.fromkeys(fort_cids + ruler_cids))
    masked_names: Dict[str, str] = {}
    for cid in all_candidate_ids:
        masked_names[cid] = _lord_perceived_name(conn, pid, cid, fam_ids=fam_ids)

    lord_fenced = _fenced_age(conn, pid)

    out: List[dict] = []
    for pur_id in LORD_PURSUITS:
        spec = PURSUITS[pur_id]
        label = LORD_LABELS[pur_id]
        family = LORD_FAMILY[pur_id]
        cost_word = _cost_word_for_pursuit(pur_id)
        needs_target = pur_id in _TARGETED_LORD_PURSUITS

        targets: List[dict] = []
        unavailable_reason: Optional[str] = None

        if pur_id in _BABY_PURSUITS:
            # his spouses, lovers and concubines in the hall (try_for_baby: of the opposite sex);
            # the odds word is the first beat's chance of a child
            bb = spec.get("baby") or {}
            p_first = float(bb.get("first") or 0.0) * float(bb.get("factor") or 1.0)
            already_preg = pur_id == "try_for_baby" and _player_known_pregnant(conn, pid)
            if not already_preg:
                for tid in baby_targets(conn, pid, pur_id, fort_cids):
                    t_name = masked_names.get(tid) or _lord_perceived_name(conn, pid, tid, fam_ids=fam_ids)
                    targets.append({"id": tid, "name": t_name,
                                    "odds_word": officer_missions.odds_word(p_first), "why": ""})
            entry = {
                "id": pur_id, "label": label, "family": family, "targets": targets,
                "odds_word": officer_missions.odds_word(p_first), "cost_word": cost_word,
                "risk_line": RISK_LINES.get(pur_id, ""),
            }
            if already_preg:
                entry["available"] = False
                entry["why_not"] = "You are already with child."
                entry["unavailable"] = "You are already with child."
            elif not targets:
                entry["unavailable"] = "no spouse, lover or concubine of yours is in the hall"
            out.append(entry)
            continue

        if needs_target:
            if pur_id == "win_favour":
                cand_ids = all_candidate_ids
            else:
                cand_ids = fort_cids

            for tid in cand_ids:
                if tid == pid:
                    continue
                if pur_id in _ROMANCE_PURSUITS:
                    if lord_fenced or _romance_blocked(conn, pid, tid):
                        continue
                # the odds AGAINST THIS SOUL: the dice weigh the regard of the one aimed at, so
                # one word for the whole pursuit (the first target's) told the player nothing
                # about whom he chose (user 11-03: 'how is it decided how they respond?')
                t_name = masked_names.get(tid) or _lord_perceived_name(conn, pid, tid, fam_ids=fam_ids)
                try:
                    tp, t_terms = contest_for_pursuit(conn, pid, pur_id, tid, lord_id=pid)
                    t_odds = officer_missions.odds_word(tp)
                    t_why = _why_phrase(t_terms, t_name, spec.get("skill"), tp)
                except Exception as exc:
                    print(f"[span] odds for {tid} skipped: {exc}")
                    t_odds = ""
                    t_why = ""
                targets.append({
                    "id": tid,
                    "name": t_name,
                    "odds_word": t_odds,
                    "why": t_why,
                })

            if not targets:
                if pur_id in _ROMANCE_PURSUITS:
                    unavailable_reason = "no eligible soul in the hall to flirt with"
                else:
                    unavailable_reason = "no known soul in the hall"

        if needs_target:
            if targets:
                p, _ = contest_for_pursuit(conn, pid, pur_id, targets[0]["id"], lord_id=pid)
            else:
                p = float(spec["base"])
        else:
            p, _ = contest_for_pursuit(conn, pid, pur_id, None, lord_id=pid)

        odds_w = officer_missions.odds_word(p)
        entry: Dict[str, Any] = {
            "id": pur_id,
            "label": label,
            "family": family,
            "targets": targets,
            "odds_word": odds_w,
            "cost_word": cost_word,
            "risk_line": RISK_LINES.get(pur_id, ""),
        }
        if unavailable_reason is not None:
            entry["unavailable"] = unavailable_reason
        out.append(entry)

    return out


def validate_lord_slots(
    conn,
    pid: str,
    slots: Any = None,
    days: Optional[int] = None,
) -> Tuple[bool, Optional[str], List[dict]]:
    """Validate and normalize the lord's pursuit slots for `start()`.

    The lord may pick the same pursuit in multiple slots AT DIFFERENT TARGETS
    (they roll separately and share `EDGE_SPAN_CAP`); the identical
    (pursuit, target) pair twice is refused (the Span book refuses it too: the
    same flirt toward the same soul in two slots was just a doubled roll). Feast and Win Favour are allowed even when the
    treasury is empty (the cost is clamped at beat resolution).
    """
    # Support both (conn, pid, slots, days) and (conn, pid, days, slots)
    if isinstance(slots, int) and (days is None or isinstance(days, list)):
        days, slots = slots, days

    max_slots = slots_for(int(days)) if days is not None else 3
    if slots is None:
        return True, None, []
    if not isinstance(slots, list):
        return False, "pursuit slots must be a list", []
    if len(slots) > max_slots:
        return False, f"a {int(days or 0)}-day span allows at most {max_slots} pursuit slot(s)", []

    menu = {item["id"]: item for item in lord_menu(conn, pid, days)}
    cleaned: List[dict] = []
    seen_pairs = set()

    for idx, raw in enumerate(slots):
        if raw is None:
            continue
        if isinstance(raw, str):
            pur_id = raw.strip()
            target_id = ""
        elif isinstance(raw, dict):
            pur_id = str(raw.get("pursuit") or raw.get("id") or "").strip()
            target_id = str(raw.get("target") or "").strip()
        else:
            return False, "invalid pursuit slot entry", []

        if not pur_id:
            continue
        if pur_id not in menu:
            return False, f"unknown lord pursuit '{pur_id}'", []

        mitem = menu[pur_id]
        if pur_id in _BABY_PURSUITS:
            if not target_id:
                return False, f"pursuit '{pur_id}' requires a target", []
            if target_id not in {t["id"] for t in (mitem.get("targets") or [])}:
                return False, f"that soul is not one you may lie with for '{pur_id}'", []
        elif pur_id in _TARGETED_LORD_PURSUITS:
            if not target_id:
                return False, f"pursuit '{pur_id}' requires a target", []
            if pur_id in _ROMANCE_PURSUITS and _romance_blocked(conn, pid, target_id):
                return False, "that target is barred for flirtation", []
            valid_tids = {t["id"] for t in (mitem.get("targets") or [])}
            if target_id not in valid_tids:
                tinfo = _char_info(conn, target_id)
                if not tinfo or tinfo["is_dead"] or target_id == pid:
                    return False, f"invalid target for '{pur_id}'", []
                if pur_id in _ROMANCE_PURSUITS:
                    return False, "that target is not eligible for flirtation", []
        else:
            target_id = ""

        if (pur_id, target_id) in seen_pairs:
            return False, "that pursuit is already chosen for the same soul", []
        seen_pairs.add((pur_id, target_id))

        cleaned.append({
            "slot": idx,
            "pursuit": pur_id,
            "target": target_id,
        })

    return True, None, cleaned


# ---------------------------------------------------------------------------
# Edge cap, stat helpers, treasury / gold helpers
# ---------------------------------------------------------------------------

def _apply_capped_edge_bump(
    conn,
    span: dict,
    frm: str,
    to: str,
    stat_key: str,
    raw_delta: int,
) -> int:
    """Apply `raw_delta` to `frm -> to` on `stat_key` capped at `EDGE_SPAN_CAP`."""
    if not frm or not to or frm == to or not raw_delta:
        return 0
    table = _STAT_TO_EDGE_TABLE.get(stat_key)
    if not table:
        return 0

    totals = span.setdefault("edge_totals", {})
    cap_key = f"{frm}|{to}|{stat_key}"
    cur = int(totals.get(cap_key, 0) or 0)
    if raw_delta > 0:
        room = max(0, EDGE_SPAN_CAP - cur)
        actual = min(int(raw_delta), room)
    else:
        room = max(0, EDGE_SPAN_CAP + cur)
        actual = -min(abs(int(raw_delta)), room)

    if actual == 0:
        return 0

    try:
        from db import drama_engine
        drama_engine._bump_edge(conn, frm, to, table, int(actual))
        totals[cap_key] = cur + int(actual)
        # The beat in flight collects what it moved (who, which stat, how
        # much) so the Chronicle can show the lord the regard each pursuit
        # earned him; run_beat folds this into the beat's record.
        span.setdefault("_beat_edges", []).append(
            [str(frm), str(to), str(stat_key), int(actual)])
        return int(actual)
    except Exception as exc:
        print(f"[span] _bump_edge({frm}->{to}, {table}, {actual}) skipped: {exc}")
        return 0


def _bump_char_stat(
    conn,
    cid: str,
    col: str,
    delta: int,
    lo: int = 0,
    hi: int = 100,
    now_min: Optional[int] = None,
    why: str = "span",
) -> int:
    if not cid or not delta or col not in ("stress", "piety", "health"):
        return 0
    try:
        row = _one(
            conn,
            f"MATCH (c:Character {{id: $cid}}) RETURN coalesce(c.{col}, 0)",
            {"cid": cid},
        )
        if not row:
            return 0
        old_val = int(row[0] or 0)
        if col == "stress":
            from db import affect
            new_val = affect.feel(conn, cid, stress=int(delta), now_min=now_min, why=why, tag="span", grave=True)
            return (int(new_val) - old_val) if new_val is not None else 0
        if col == "piety":
            from db import religion
            new_val = religion.grant_piety(conn, cid, int(delta), reason=why)
            return (int(new_val) - old_val) if new_val is not None else 0
        new_val = max(lo, min(hi, old_val + int(delta)))
        actual = new_val - old_val
        if actual != 0:
            conn.execute(
                f"MATCH (c:Character {{id: $cid}}) SET c.{col} = $val",
                {"cid": cid, "val": int(new_val)},
            )
        return actual
    except Exception as exc:
        print(f"[span] _bump_char_stat({cid}, {col}) skipped: {exc}")
        return 0


def _bump_char_skill_once(
    conn,
    span: dict,
    cid: str,
    skill_name: str,
    delta: int = 1,
    once_per_span: bool = True,
    why: str = "span",
) -> int:
    from db import skills as _skills
    if not cid or skill_name not in _skills.SKILLS or delta <= 0:
        return 0
    gained = span.setdefault("skill_gains", {})
    key = f"{cid}|{skill_name}"
    if once_per_span and gained.get(key):
        return 0
    try:
        _skills.ensure_schema(conn)
        cur = _skills.skill_of(conn, cid, skill_name)
        if cur >= _skills.SKILL_MAX:
            return 0
        new_val = _skills.add_skill(conn, cid, skill_name, int(delta), why)
        actual = new_val - cur
        if actual > 0:
            gained[key] = int(gained.get(key, 0) or 0) + actual
        return actual
    except Exception as exc:
        print(f"[span] _bump_char_skill_once({cid}, {skill_name}) skipped: {exc}")
        return 0


def _deduct_lord_treasury_clamped(conn, pid: str, want_pence: int, why: str) -> int:
    """Deduct up to `want_pence` from the lord's county TitleNode.gold, clamping silently."""
    if not pid or want_pence <= 0:
        return 0
    try:
        row = _one(
            conn,
            "MATCH (c:Character {id: $pid})-[:HOLDS_TITLE]->(t:TitleNode) "
            "WHERE t.tier = 'Count' "
            "RETURN t.id, coalesce(t.gold, 0) ORDER BY t.id LIMIT 1",
            {"pid": pid},
        )
        if not row:
            row = _one(
                conn,
                "MATCH (c:Character {id: $pid})-[:HOLDS_TITLE]->(t:TitleNode) "
                "RETURN t.id, coalesce(t.gold, 0) ORDER BY t.id LIMIT 1",
                {"pid": pid},
            )
        if row:
            tid, avail = str(row[0]), max(0, int(row[1] or 0))
            actual = min(avail, int(want_pence))
            if actual < int(want_pence):
                print(
                    f"[span] {why} title gold clamped for {pid}: "
                    f"had {avail}d, wanted {int(want_pence)}d"
                )
            if actual > 0:
                conn.execute(
                    "MATCH (t:TitleNode {id: $tid}) "
                    "SET t.gold = coalesce(t.gold, 0) - $amt",
                    {"tid": tid, "amt": int(actual)},
                )
            return int(actual)

        crow = _one(
            conn,
            "MATCH (c:Character {id: $pid}) RETURN coalesce(c.gold, 0) ORDER BY c.id LIMIT 1",
            {"pid": pid},
        )
        avail = max(0, int(crow[0] or 0)) if crow else 0
        actual = min(avail, int(want_pence))
        if actual < int(want_pence):
            print(
                f"[span] {why} gold clamped for {pid}: "
                f"had {avail}d, wanted {int(want_pence)}d"
            )
        if actual > 0:
            conn.execute(
                "MATCH (c:Character {id: $pid}) SET c.gold = coalesce(c.gold, 0) - $amt",
                {"pid": pid, "amt": int(actual)},
            )
        return int(actual)
    except Exception as exc:
        print(f"[span] _deduct_lord_treasury_clamped({pid}, {why}) skipped: {exc}")
        return 0


def _credit_char_gold(conn, cid: str, pence: int) -> None:
    if not cid or pence <= 0:
        return
    try:
        conn.execute(
            "MATCH (c:Character {id: $cid}) SET c.gold = coalesce(c.gold, 0) + $amt",
            {"cid": cid, "amt": int(pence)},
        )
    except Exception as exc:
        print(f"[span] _credit_char_gold({cid}) skipped: {exc}")


# ---------------------------------------------------------------------------
# Chronicle line formatting from CHRONICLE_LORD / CHRONICLE_HOUSE
# ---------------------------------------------------------------------------

def _chronicle_line_for_beat(
    conn,
    lord_id: str,
    actor: str,
    pursuit_id: str,
    target: str,
    band: str,
    *,
    brawl_a: str = "",
    brawl_b: str = "",
    p: Optional[float] = None,
) -> Tuple[str, bool]:
    """Look up the Chronicle line from `CHRONICLE_LORD` or `CHRONICLE_HOUSE`.

    `p` (the beat's odds) turns the lord's good result on a TARGETED pursuit into an
    against-the-odds line when p < 0.35; every other line is unchanged."""
    col = BAND_COLUMN.get(band)
    if col is None:
        return "", False

    fam_ids = _family_ids_of(conn, lord_id) if lord_id else set()
    actor_is_lord = bool(lord_id and actor == lord_id)

    if actor_is_lord:
        row = CHRONICLE_LORD.get(pursuit_id)
        if not row or col >= len(row):
            return "", False
        tmpl = row[col]
        if not tmpl:
            return "", False
        a_cid = brawl_a or actor
        t_cid = brawl_b or target
        a_name = (
            _lord_perceived_name(conn, lord_id, a_cid, fam_ids=fam_ids)
            if a_cid
            else "someone"
        )
        t_name = (
            _lord_perceived_name(conn, lord_id, t_cid, fam_ids=fam_ids)
            if t_cid
            else "another guest"
        )
        line = tmpl.format(a=a_name, t=t_name)
        if (col == 0 and p is not None and float(p) < 0.35
                and pursuit_id in _TARGETED_LORD_PURSUITS and t_cid):
            line = "Against the odds, " + line[0].lower() + line[1:]
            # a name opens its own sentence in the table lines ("{t} warmed ..."): keep its capital
            if tmpl.startswith("{t}"):
                line = "Against the odds, " + tmpl.format(a=a_name, t=t_name)
        return line, True

    actual_id = _actual_pursuit_id(pursuit_id, actor, target, lord_id)
    lookup_id = (
        "undermine_found_out"
        if (actual_id == "undermine" and band == BAND_DISASTER)
        else actual_id
    )
    # Aimed at the lord himself: the "@lord" line speaks to him ("your regard"),
    # never "{t}'s" with {t} = "you" (span_tables.CHRONICLE_HOUSE).
    if lord_id and target == lord_id and (lookup_id + "@lord") in CHRONICLE_HOUSE:
        lookup_id = lookup_id + "@lord"
    row = CHRONICLE_HOUSE.get(lookup_id)
    if not row or col >= len(row):
        return "", False
    tmpl = row[col]
    if not tmpl:
        return "", False

    visible = bool(
        (lord_id and target == lord_id)
        or (actual_id in ("undermine", "undermine_found_out") and band == BAND_DISASTER)
        or actual_id in ("flirt_at_lord", "seek_advancement", "petition")
    )
    if not visible:
        return "", False

    a_name = _lord_perceived_name(conn, lord_id, actor, fam_ids=fam_ids)
    t_name = (
        "you"
        if (target and target == lord_id)
        else (_lord_perceived_name(conn, lord_id, target, fam_ids=fam_ids) if target else "someone")
    )
    return tmpl.format(a=a_name, t=t_name), True


# ---------------------------------------------------------------------------
# Pursuit-specific beat side effects
# ---------------------------------------------------------------------------

def _apply_edge_dict(
    conn,
    span: dict,
    frm: str,
    to: str,
    edge_spec: dict,
    band: str,
    days: int,
    *,
    scale_values: bool = True,
) -> Dict[str, int]:
    applied: Dict[str, int] = {}
    if not frm or not to or not edge_spec:
        return applied
    for stat_key, raw_amt in edge_spec.items():
        amt = scaled(int(raw_amt), band, days) if scale_values else int(raw_amt)
        if amt == 0:
            continue
        actual = _apply_capped_edge_bump(conn, span, frm, to, stat_key, amt)
        if actual != 0:
            applied[f"{frm}->{to}:{stat_key}"] = actual
    return applied


def _apply_self_dict(
    conn,
    span: dict,
    actor: str,
    actor_roles: List[str],
    self_spec: dict,
    pur_spec: dict,
    band: str,
    days: int,
    eff_branch: Optional[dict] = None,
    now_min: Optional[int] = None,
) -> Dict[str, int]:
    applied: Dict[str, int] = {}
    if not actor or not self_spec:
        return applied

    from db import household_generator, skills as _skills
    branch = eff_branch if isinstance(eff_branch, dict) else {}
    once_per_span = bool(
        branch.get("skill_once_per_span", pur_spec.get("skill_once_per_span", True))
    )
    stew_roles_raw = (
        branch.get("stewardship_for_roles")
        or pur_spec.get("stewardship_for_roles")
        or ()
    )
    stew_roles = tuple(str(r).lower() for r in stew_roles_raw)
    actor_roles_low = {str(r).lower() for r in (actor_roles or [])}
    rk = (household_generator.role_key_of(actor_roles or []) or "").lower()
    if rk:
        actor_roles_low.add(rk)

    for key, raw_amt in self_spec.items():
        if key in _skills.SKILLS:
            skill_to_bump = key
            if key == "learning" and stew_roles and (actor_roles_low & set(stew_roles)):
                skill_to_bump = "stewardship"
            gained = _bump_char_skill_once(
                conn,
                span,
                actor,
                skill_to_bump,
                delta=int(raw_amt),
                once_per_span=once_per_span,
            )
            if gained:
                applied[skill_to_bump] = gained
        elif key in ("stress", "piety", "health"):
            amt = scaled(int(raw_amt), band, days)
            lo = 1 if key == "health" else 0
            actual = _bump_char_stat(conn, actor, key, amt, lo=lo, hi=100, now_min=now_min)
            if actual:
                applied[key] = actual
    return applied


def _advance_courtship_arc(
    conn,
    fort_id: str,
    actor: str,
    target: str,
    steps: int,
    now_min: int,
) -> int:
    if not fort_id or not actor or not target or steps <= 0:
        return 0
    if _romance_blocked(conn, actor, target):
        return 0
    try:
        import json as _json
        from db import drama_engine, romance_engine

        arc = romance_engine.arc_for_pair(conn, actor, target)
        if arc is None:
            romance_engine.begin_arc(
                conn,
                fort_id,
                {"cid": actor},
                {"cid": target},
                int(now_min),
            )
            arc = romance_engine.arc_for_pair(conn, actor, target)
        if arc is None:
            fa = romance_engine._char_facts(conn, actor)
            fb = romance_engine._char_facts(conn, target)
            if not fa or not fb or fa["dead"] or fb["dead"]:
                return 0
            if "Player" in fa["roles"] or "Player" in fb["roles"]:
                return 0
            day = drama_engine.date_of_abs(int(now_min))
            arc_id = f"rom_{fort_id}_{actor[:8]}_{day.toordinal()}"
            affair = romance_engine._bound_elsewhere(conn, actor, target) or romance_engine._bound_elsewhere(conn, target, actor)
            detail = {
                "courter_name": str(fa["name"] or ""),
                "courtee_name": str(fb["name"] or ""),
                "affair": bool(affair),
                "dates": 0,
                "next_date_min": int(now_min),
                "history": [],
                "outcome": None,
            }
            if not _one(conn, "MATCH (e:EventNode {id: $id}) RETURN e.id ORDER BY e.id LIMIT 1", {"id": arc_id}):
                conn.execute(
                    """
                    CREATE (e:EventNode {id: $id, description: $descr, type: 'romance_arc',
                        fort_id: $fort, room_id: '', room_name: '',
                        subject_id: $subj, target_id: $targ, thread_id: '',
                        template_key: 'romance', state: 'active', juiciness: $j,
                        is_public: false, abs_minute: $abs, duration_min: 0,
                        created_date: $day, rumor_t0: 0, detail: $detail})
                    """,
                    {
                        "id": arc_id,
                        "descr": f"arc:romance ({fa['name']} courts {fb['name']})",
                        "fort": str(fort_id),
                        "subj": str(actor),
                        "targ": str(target),
                        "j": 8 if affair else 4,
                        "abs": int(now_min),
                        "day": day,
                        "detail": _json.dumps(detail),
                    },
                )
            arc = romance_engine.arc_for_pair(conn, actor, target)
        if not arc:
            return 0

        d = arc.setdefault("detail", {})
        advanced = 0
        for _ in range(int(steps)):
            if arc.get("state") != "active":
                break
            n = int(d.get("dates") or 0) + 1
            d["dates"] = n
            hist = list(d.get("history") or [])
            hist.append({
                "n": n,
                "went": "well",
                "choice": "undecided",
                "min": int(now_min),
            })
            d["history"] = hist
            advanced += 1
            if n >= romance_engine.DATE_MAX:
                att = drama_engine.feel_between(conn, arc["courtee"], arc["courter"])["attraction"]
                yes = h01(f"{arc['id']}|answer") < romance_engine.courtship_accept_p(att)
                if yes:
                    drama_engine._ensure_flag_edge(conn, actor, target, "IS_LOVER")
                    d["outcome"] = "lovers"
                else:
                    d["outcome"] = "rebuffed"
                romance_engine._set_state(conn, arc, "culminated")
        romance_engine._save_detail(conn, arc)
        return advanced
    except Exception as exc:
        print(f"[span] _advance_courtship_arc({actor}, {target}) skipped: {exc}")
        return 0


def _acquaintances_of_target(
    conn,
    fort_id: str,
    actor: str,
    target: str,
    limit: int,
    seed_prefix: str,
) -> List[str]:
    cands = [c for c in _fort_souls(conn, fort_id) if c not in (actor, target)]
    if not cands or limit <= 0:
        return []
    met = set()
    try:
        for (cid,) in _rows(
            conn,
            "MATCH (t:Character {id: $tid})-[:HAS_MET|OPINION_OF]-(c:Character) "
            "WHERE c.id IN $ids RETURN DISTINCT c.id ORDER BY c.id",
            {"tid": target, "ids": cands},
        ):
            if cid:
                met.add(str(cid))
    except Exception as exc:
        print(f"[span] _acquaintances_of_target({target}) skipped: {exc}")
    pool = [c for c in cands if c in met] or cands
    ranked = sorted(pool, key=lambda c: (h01(f"{seed_prefix}|acq|{c}"), c))
    return ranked[: int(limit)]


def _direct_vassal_rulers_of_lord(conn, lord_id: str) -> List[str]:
    """Return living Character ids of direct vassal rulers of `lord_id`."""
    if not lord_id:
        return []
    try:
        rows = _rows(
            conn,
            "MATCH (lord:Character {id: $pid})-[:HOLDS_TITLE]->(:TitleNode)"
            "<-[:DE_FACTO_VASSAL_OF]-(:TitleNode)<-[:HOLDS_TITLE]-(v:Character) "
            "WHERE coalesce(v.is_dead, false) = false AND v.id <> $pid "
            "RETURN DISTINCT v.id ORDER BY v.id",
            {"pid": lord_id},
        )
        return [str(r[0]) for r in rows if r and r[0]]
    except Exception as exc:
        print(f"[span] _direct_vassal_rulers_of_lord({lord_id}) skipped: {exc}")
        return []


def _record_span_deed(
    conn,
    kind: str,
    actor: str,
    *,
    victim_id: str = "",
    partner_ids: Tuple[str, ...] = (),
    fort_id: str = "",
    now_min: int = 0,
    text: str = "",
    witnesses: Tuple[str, ...] = (),
) -> Optional[str]:
    try:
        from db import deeds, justice_engine
        deeds.ensure_schema(conn)
        county_id = justice_engine.county_of(conn, fort_id) if fort_id else ""
        rrow = _one(
            conn,
            "MATCH (c:Character {id: $cid})-[:LOCATED_IN]->(l:LocationNode) "
            "RETURN l.id ORDER BY l.id LIMIT 1",
            {"cid": actor},
        )
        place_id = str(rrow[0]) if (rrow and rrow[0]) else (fort_id or "")
        did = deeds.record(
            conn,
            kind,
            actor,
            partner_ids=tuple(partner_ids),
            victim_id=victim_id,
            place_id=place_id,
            fort_id=fort_id or "",
            county_id=county_id or "",
            minute=int(now_min),
            text=text or f"{kind} during span",
            origin="span",
            witnesses=tuple(witnesses),
        )
        if victim_id and did:
            if deeds._is_player(conn, victim_id):
                from db import word
                seat = fort_id or word.seat_of(conn, victim_id) or ""
                bearer = next((w for w in witnesses
                               if w and w not in (victim_id, actor)), "")
                if not bearer and seat:
                    bearer = word.steward_of(conn, seat) or ""
                if bearer == actor:
                    bearer = ""
                word.send_word(
                    conn,
                    facts=[text or f"{kind} during span"],
                    subjects=[c for c in (actor, *partner_ids)
                              if c and c != victim_id],
                    origin_id=seat or place_id,
                    scope=word.HOUSEHOLD,
                    kind=f"span_{kind}",
                    bearer=bearer or None,
                    at_minute=int(now_min),
                    deed_id=did,
                )
            else:
                deeds.learn(
                    conn,
                    victim_id,
                    did,
                    "told",
                    minute=int(now_min),
                    # the span moved opinion/trust itself; the victim's ESTEEM
                    # of the doer is judged here (esteem-flags, Argon 10-20)
                    feel="esteem",
                    queue=False,
                )
        return did
    except Exception as exc:
        print(f"[span] _record_span_deed({kind}, {actor}) skipped: {exc}")
        return None


def _queue_petition(conn, span: dict, actor: str, pur_id: str, lord_id: str,
                    day_ord: int = 0) -> None:
    """A petition rolled in the Span. TWO writes, on purpose: the span's own dict
    keeps the Chronicle's line ("waits on you with a petition"), and the petition
    itself is minted into matters_state (db/petitions.py) so it SURVIVES the next
    span and stands on the docket with its lapse date. The store refuses a second
    from the same soul, a ninth, and a soul who may not petition; the chronicle
    line is written only when the store opened it (bf1104c)."""
    petitions = span.setdefault("petitions", [])
    if any(isinstance(p, dict) and p.get("cid") == actor for p in petitions):
        return
    info = _char_info(conn, actor)
    name = info["name"] if info else actor
    roles = info["roles"] if info else []
    ask = "sought your favour in the hall"
    officer_text = ""
    kind = pur_id
    if pur_id == "petition":
        try:
            from db import household_generator, span_choice
            role_key = household_generator.role_key_of(roles)
            officer_ask = span_choice._officer_petition_ask(conn, actor, role_key, lord_id)
            if officer_ask:
                ask = officer_text = str(officer_ask)
        except Exception as exc:
            print(f"[span] _queue_petition officer_ask({actor}) skipped: {exc}")
    else:
        ask = "asked to be remembered for advancement"
    # bf1104c W4: the store is asked FIRST; a petition it refuses (already of the household, a
    # minor, resting...) writes no Chronicle line either - the line used to be written regardless
    opened = None
    try:
        from db import petitions as _petitions
        from db.household_generator import role_key_of as _rk
        extra = {"seat_role": _rk(roles)} if (officer_text and _rk(roles)) else None
        opened = _petitions.open_petition(
            conn, "officer" if officer_text else "advancement", actor,
            int(day_ord or 0), name=name, ask=officer_text, pid=lord_id, extra=extra)
    except Exception as exc:
        print(f"[span] _queue_petition store({actor}) skipped: {exc}")
    if opened is None:
        return
    petitions.append({
        "cid": actor,
        "name": name,
        "roles": roles,
        "kind": kind,
        "ask": ask,
    })


def _resolve_scheme_beat(
    conn,
    span: dict,
    actor: str,
    fort_id: str,
    day_ord: int,
    spec: dict,
    *,
    target_id: str = "",
    lord_id: str = "",
) -> Tuple[str, Dict[str, Any]]:
    """Open at most 1 willed drama thread per span per settlement when active threads < cap."""
    opened_by_fort = span.setdefault("scheme_threads_by_fort", {})
    if spec.get("once_per_span") and (opened_by_fort.get(fort_id) or span.get("scheme_thread_opened")):
        return BAND_FAILURE, {"thread_opened": False}
    if not fort_id:
        return BAND_FAILURE, {"thread_opened": False}
    try:
        from db import drama_engine, span_choice
        threads = drama_engine._load_threads(conn, fort_id)
        cap = int(spec.get("active_threads_below") or drama_engine.ACTIVE_THREAD_CAP)
        active = [
            t for t in (threads or [])
            if isinstance(t, dict) and t.get("state") == "active"
        ]
        if len(active) >= cap:
            return BAND_FAILURE, {"thread_opened": False}

        cands = [c for c in _fort_souls(conn, fort_id) if c != actor]
        if not cands:
            return BAND_FAILURE, {"thread_opened": False}

        now_min = int(day_ord) * 1440 + 12 * 60
        op_map: Dict[Tuple[str, str], int] = {}
        try:
            for r in _rows(
                conn,
                "MATCH (a:Character {id: $aid})-[rel:OPINION_OF]->(b:Character) "
                "WHERE b.id IN $ids RETURN b.id, coalesce(rel.score, 0) ORDER BY b.id",
                {"aid": actor, "ids": cands},
            ):
                if r and r[0]:
                    op_map[(actor, str(r[0]))] = int(r[1] or 0)
        except Exception as exc:
            print(f"[span] _resolve_scheme_beat op_map({actor}) skipped: {exc}")

        griev_target = span_choice._grievance_target_for(
            conn,
            actor,
            fort_id,
            now_min,
            set(cands),
            op_map,
            lord_id or "",
        )
        chosen_target = (
            target_id
            if (target_id and target_id in cands)
            else (griev_target or cands[0])
        )
        if not chosen_target:
            return BAND_FAILURE, {"thread_opened": False}

        a_info = _char_info(conn, actor)
        b_info = _char_info(conn, chosen_target)
        a_dict = {"cid": actor, "name": (a_info["name"] if a_info and a_info["name"] else actor)}
        b_dict = {
            "cid": chosen_target,
            "name": (b_info["name"] if b_info and b_info["name"] else chosen_target),
        }
        day_date = datetime.date.fromordinal(max(1, int(day_ord)))
        tdict = drama_engine.create_willed_thread(
            conn, fort_id, "feud", a_dict, b_dict, day_date
        )
        if tdict:
            opened_by_fort[fort_id] = True
            span["scheme_thread_opened"] = True
            tid = tdict.get("id") if isinstance(tdict, dict) else str(tdict)
            return BAND_SUCCESS, {
                "thread_opened": True,
                "thread_id": tid,
                "target": chosen_target,
            }
    except Exception as exc:
        print(f"[span] _resolve_scheme_beat({actor}) skipped: {exc}")
    return BAND_FAILURE, {"thread_opened": False}


def _apply_effects_table(
    conn,
    span: dict,
    actor: str,
    actor_roles: List[str],
    actual_id: str,
    target_id: str,
    lord_id: str,
    fort_id: str,
    eff_branch: dict,
    spec: dict,
    band: str,
    days: int,
    start_day: int,
    day_ord: int,
    now_min: int,
    die_key: str,
    companions_out: List[str],
) -> Dict[str, Any]:
    """Apply every effect key from `span_tables.PURSUITS[actual_id]`'s branch."""
    effects: Dict[str, Any] = {}
    if not isinstance(eff_branch, dict) or not eff_branch:
        return effects

    # AIMED AT THE LORD (user 11-04): when a soul sets a pursuit on the lord, the DICE move no regard in
    # either direction - the lord decides how it went (span_engine.toward_answer), and his answer moves the
    # actor's feelings by this same table, once per beat (apply_toward_answer). Non-feeling effects stay
    # (a gift's coin, a court arc, a flirt triumph's queued approach).
    at_lord = bool(
        lord_id and actor != lord_id and actual_id in TOWARD_ASK_CHOICES
        and (target_id == lord_id or (not target_id and actual_id == "flirt_at_lord"))
    )
    if "to_actor" in eff_branch and target_id and not at_lord:
        edge_spec = eff_branch["to_actor"]
        effects.update(
            _apply_edge_dict(conn, span, target_id, actor, edge_spec, band, days)
        )
        # TWO NPCs AIM AT EACH OTHER (user 11-04): the one who made the effort moves too, at HALF the
        # target's move (half away from zero, at least 1), same sign - warms to someone who warmed to
        # them, stung by a rebuff. Never when either is the lord.
        if actor != lord_id and target_id != lord_id and target_id != actor:
            for stat_key, raw_amt in edge_spec.items():
                amt = scaled(int(raw_amt), band, days)
                half = int(abs(amt) * 0.5 + 0.5)
                if half <= 0:
                    continue
                if amt < 0:
                    half = -half
                got = _apply_capped_edge_bump(conn, span, actor, target_id, stat_key, half)
                if got:
                    effects[f"{actor}->{target_id}:{stat_key}"] = got
    if "of_actor" in eff_branch and not at_lord:
        dest = target_id or lord_id
        if dest:
            effects.update(
                _apply_edge_dict(conn, span, actor, dest, eff_branch["of_actor"], band, days)
            )
    if "of_actor_lord" in eff_branch and lord_id and not at_lord:
        effects.update(
            _apply_edge_dict(conn, span, actor, lord_id, eff_branch["of_actor_lord"], band, days)
        )
    if "self" in eff_branch:
        self_spec = eff_branch["self"]
        # Q3 (11-14): the LORD's study reads an unread book for the span IN PLACE OF the generic lesson,
        # through the books latch (one lesson per title per reader for ever). Once a book finishes and
        # gives its lesson (`book_lesson_given`), every study beat of this span drops the generic
        # "learning" step; a partial reading or a span with no unread book keeps the generic lesson.
        lord_study = bool(actual_id == "study" and lord_id and actor == lord_id and "learning" in self_spec)
        if lord_study:
            try:
                from db import books
                read = books.span_study(conn, span, actor, days)
            except Exception as exc:
                print(f"[span] study book skipped: {exc}")
                read = None
            if read:
                effects["book"] = {k: read[k] for k in ("book_key", "name", "skill", "finished")}
                if read.get("lesson"):
                    effects["book"]["lesson"] = read["lesson"].get("slug")
                    span["book_lesson_given"] = True
            if span.get("book_lesson_given"):
                self_spec = {k: v for k, v in self_spec.items() if k != "learning"}
        self_applied = _apply_self_dict(
            conn,
            span,
            actor,
            actor_roles,
            self_spec,
            spec,
            band,
            days,
            eff_branch=eff_branch,
            now_min=now_min,
        )
        if lord_study and not span.get("book_lesson_given"):
            if "learning" in self_applied or "stewardship" in self_applied:
                span["study_lesson_given"] = True
        effects.update(self_applied)

    # Courtship arc advancement
    if eff_branch.get("arc_advance") and target_id:
        steps = max(1, scaled(int(eff_branch["arc_advance"]), band, days))
        effects["arc_advanced"] = _advance_courtship_arc(
            conn, fort_id, actor, target_id, steps, now_min
        )

    # Undermine acquaintances_of_target (+ acquaintances_max)
    if "acquaintances_of_target" in eff_branch and target_id:
        acq_max = int(eff_branch.get("acquaintances_max") or 3)
        acq_spec = eff_branch["acquaintances_of_target"]
        acqs = _acquaintances_of_target(conn, fort_id, actor, target_id, acq_max, die_key)
        for acq in acqs:
            if isinstance(acq_spec, dict):
                _apply_edge_dict(conn, span, acq, target_id, acq_spec, band, days)
            else:
                acq_delta = scaled(int(acq_spec), band, days)
                _apply_capped_edge_bump(conn, span, acq, target_id, "opinion", acq_delta)
        effects["acquaintances"] = acqs

    # Devotion chaplain_opinion
    if "chaplain_opinion" in eff_branch and fort_id:
        chap_delta = scaled(int(eff_branch["chaplain_opinion"]), band, days)
        for cid in _fort_souls(conn, fort_id):
            if cid == actor:
                continue
            cinfo = _char_info(conn, cid)
            if not cinfo:
                continue
            roles_low = {str(r).lower() for r in cinfo["roles"]}
            if "chaplain" in roles_low or "priest" in roles_low:
                _apply_capped_edge_bump(conn, span, cid, actor, "opinion", chap_delta)
                effects["chaplain"] = cid
                break

    # Proselytise (CONVERSION V4b, C4): the beat's success makes the V3 ask - the asked soul answers in its own
    # turn (or by the rules). Reads span_tables.PURSUITS['proselytise']['success']['preach'].
    if eff_branch.get("preach") and target_id and target_id != lord_id:
        try:
            from db import faith_spread
            asked = faith_spread.make_ask(conn, actor, target_id, day_ord)
            effects["preach_asked"] = bool(asked.get("ok"))
            effects["preach_status"] = asked.get("status") or asked.get("reason") or ""
        except Exception as exc:
            print(f"[span] proselytise ask skipped: {exc}")

    # Petition queuing (seek_advancement, petition)
    if eff_branch.get("petition") and lord_id and actor != lord_id:
        _queue_petition(conn, span, actor, actual_id, lord_id, day_ord=day_ord)
        effects["petition_queued"] = True

    # Feast league_opinion_of_lord
    if "league_opinion_of_lord" in eff_branch:
        lord_dest = lord_id or actor
        l_delta = scaled(int(eff_branch["league_opinion_of_lord"]), band, days)
        league_ids = list(span.get("league") or []) or _fort_souls(conn, fort_id)
        for lcid in league_ids:
            if lcid and lcid != lord_dest:
                _apply_capped_edge_bump(conn, span, str(lcid), lord_dest, "opinion", l_delta)
        effects["league_opinion_of_lord"] = l_delta

    # Family kin_opinion_of_lord
    if "kin_opinion_of_lord" in eff_branch:
        lord_dest = lord_id or actor
        k_delta = scaled(int(eff_branch["kin_opinion_of_lord"]), band, days)
        for kcid in sorted(_family_ids_of(conn, lord_dest)):
            if kcid and kcid != lord_dest:
                _apply_capped_edge_bump(conn, span, str(kcid), lord_dest, "opinion", k_delta)
        effects["kin_opinion_of_lord"] = k_delta

    # Hold court: county_unrest, vassals_opinion_of_lord, justice_cases_heard
    if (
        "county_unrest" in eff_branch
        or "vassals_opinion_of_lord" in eff_branch
        or "justice_cases_heard" in eff_branch
    ):
        try:
            from db import finance_engine, justice_engine
            finance_engine.ensure_schema(conn)
            justice_engine.ensure_schema(conn)
            fst = finance_engine._load_state(conn)
            county_id = justice_engine.county_of(conn, fort_id) if fort_id else None
            lord_dest = lord_id or actor
            if "county_unrest" in eff_branch:
                u_delta = scaled(int(eff_branch["county_unrest"]), band, days)
                unrest_map = fst.setdefault("unrest", {})
                count_tids = [
                    str(r[0])
                    for r in _rows(
                        conn,
                        "MATCH (c:Character {id: $pid})-[:HOLDS_TITLE]->(t:TitleNode) "
                        "WHERE t.tier = 'Count' RETURN t.id ORDER BY t.id",
                        {"pid": lord_dest},
                    )
                    if r and r[0]
                ]
                keys_to_update = list(count_tids)
                if county_id and county_id not in keys_to_update:
                    keys_to_update.append(county_id)
                for ukey in keys_to_update:
                    cur_u = float(unrest_map.get(ukey, 0.0) or 0.0)
                    unrest_map[ukey] = max(0.0, min(100.0, cur_u + float(u_delta)))
                finance_engine._save_state(conn, fst)
                effects["county_unrest_delta"] = u_delta
            if "vassals_opinion_of_lord" in eff_branch:
                v_delta = scaled(int(eff_branch["vassals_opinion_of_lord"]), band, days)
                vassals = _direct_vassal_rulers_of_lord(conn, lord_dest)
                for vcid in vassals:
                    if vcid and vcid != lord_dest:
                        _apply_capped_edge_bump(conn, span, vcid, lord_dest, "opinion", v_delta)
                effects["vassals_opinion_of_lord"] = v_delta
                effects["vassals"] = vassals
            if "justice_cases_heard" in eff_branch and county_id:
                max_cases = max(1, int(eff_branch["justice_cases_heard"] or 1))
                docket = justice_engine.moot_docket(conn, county_id, before_minute=now_min)
                heard = 0
                for case in docket[:max_cases]:
                    j_events: List[str] = []
                    justice_engine.doom_at_sitting(
                        conn, case, actor, day_ord, j_events, court="hall"
                    )
                    heard += 1
                effects["justice_heard"] = heard
        except Exception as exc:
            print(f"[span] hold_court effects skipped: {exc}")

    # Drill: set drill_until_days (+ host_strength_pct) on held titles
    if "drill_until_days" in eff_branch:
        try:
            from db import finance_engine
            finance_engine.ensure_schema(conn)
            fst = finance_engine._load_state(conn)
            du = fst.setdefault("drill_until", {})
            dh = fst.setdefault("drill_host_strength_pct", {})
            end_day = start_day + days
            bonus_days = int(eff_branch["drill_until_days"])
            pct = int(eff_branch.get("host_strength_pct") or 5)
            for tid in _titles_of(conn, actor):
                du[tid] = int(end_day + bonus_days)
                dh[tid] = pct
            finance_engine._save_state(conn, fst)
            effects["drill_until"] = int(end_day + bonus_days)
            effects["host_strength_pct"] = pct
        except Exception as exc:
            print(f"[span] drill effects skipped: {exc}")

    # Hunt: companions_opinion_of_lord
    if "companions_opinion_of_lord" in eff_branch:
        lord_dest = lord_id or actor
        c_delta = scaled(int(eff_branch["companions_opinion_of_lord"]), band, days)
        if not companions_out:
            pool = [
                c
                for c in (list(span.get("league") or []) or _fort_souls(conn, fort_id))
                if c != lord_dest
            ]
            ranked = sorted(pool, key=lambda c: (h01(f"{die_key}|hunt|{c}"), c))
            companions_out.extend(ranked[:3])
        for ccid in companions_out:
            _apply_capped_edge_bump(conn, span, ccid, lord_dest, "opinion", c_delta)
        effects["companions"] = list(companions_out)
        effects["companions_opinion_of_lord"] = c_delta

    # Rest: wire conditions.note_bed so resting genuinely speeds Wounded/Ill recovery.
    if eff_branch.get("bed_min"):
        try:
            from db import conditions as _cond
            bm = max(60, scaled(int(eff_branch["bed_min"]), band, days))
            _cond.note_bed(conn, actor, bm, int(now_min))
            effects["bed_min"] = bm
        except Exception as exc:
            print(f"[span] rest note_bed skipped: {exc}")

    # Devotion penance: clear one oldest minor/moderate unabsolved sin on success/triumph.
    if eff_branch.get("penance") and band in (BAND_TRIUMPH, BAND_SUCCESS):
        try:
            srow = _one(
                conn,
                "MATCH (c:Character {id: $cid})-[e:INVOLVED_IN]->(x:Deed) "
                "WHERE e.role = 'actor' AND coalesce(x.absolved, false) = false "
                "AND coalesce(x.forum, '') IN ['church', 'both'] "
                "AND coalesce(x.severity, 0) > 0 AND coalesce(x.severity, 0) < 3 "
                "RETURN x.id ORDER BY coalesce(x.minute, 0), x.id LIMIT 1",
                {"cid": actor},
            )
            if srow and srow[0]:
                conn.execute("MATCH (x:Deed {id: $id}) SET x.absolved = true, x.absolved_by = 'span_devotion'",
                             {"id": srow[0]})
                effects["penance_absolved"] = str(srow[0])
        except Exception as exc:
            print(f"[span] devotion penance skipped: {exc}")

    # Oversee works: advance county works on normal success too (triumph uses its -1 month block).
    if eff_branch.get("work_weeks") and band != BAND_TRIUMPH:
        try:
            from db import endeavours as _end
            wk_add = max(1, scaled(int(eff_branch["work_weeks"]), band, days))
            done_w = _end.advance_county_work(conn, actor, fort_id=fort_id, weeks=wk_add)
            if done_w:
                effects["work_weeks_added"] = done_w
        except Exception as exc:
            print(f"[span] oversee_works normal step skipped: {exc}")

    # Work & trade: nudge county industry output + earn real 1:1 conserved coin from folk_d spare.
    if eff_branch.get("work_trade") or eff_branch.get("work_trade_minor"):
        try:
            from db import econ, endeavours as _end, justice_engine, purse
            co = (justice_engine.county_of(conn, fort_id) if fort_id else "") or _end._county_of_char(conn, actor)
            if co:
                est = econ.load_state(conn)
                worked = _end.credit_work_effort(conn, est, actor, county_id=co, units=1)
                want = 18 if (actor == lord_id and eff_branch.get("work_trade")) else (12 if eff_branch.get("work_trade") else 4)
                want = max(1, scaled(want, band, days))
                take = min(want, econ.folk_spare(est, co))
                paid = purse.transfer(conn, (purse.FOLK, co), (purse.CHAR, actor),
                                      take, "span_work_trade", partial=True, econ_st=est) if take > 0 else 0
                if worked or paid > 0:
                    econ.save_state(conn, est)
                if worked:
                    effects["work_effort"] = worked
                if paid > 0:
                    effects["earned_pence"] = paid
        except Exception as exc:
            print(f"[span] work_trade effects skipped: {exc}")

    return effects


# ---------------------------------------------------------------------------
# Beat resolution (`resolve_beat`)
# ---------------------------------------------------------------------------

def resolve_beat(
    conn,
    span: dict,
    actor: str,
    slot: Any = 0,
    beat: int = 0,
    *,
    pursuit: Optional[str] = None,
    target: Optional[str] = None,
) -> dict:
    """Resolve one pursuit beat for `actor` on beat day `beat`.

    Uses `officer_missions.contest_terms` with `REGARD_WEIGHTS` (+ attraction
    `ATTRACTION_WEIGHT` when `spec["attraction"]` is True), rolls
    `die = h01(f"span|{span_id}|{actor}|{slot}|{beat}")`, classifies the outcome
    band via `span_tables.band_of(p - die, risky)`, and applies scaled effects
    through `drama_engine._bump_edge` capped at `EDGE_SPAN_CAP`.
    """
    span_id = str(span.get("id") or "sp_0")
    days = max(1, int(span.get("days") or 7))
    start_day = int(span.get("start_day") or 0)
    beat_int = int(beat or span.get("done") or 0)
    day_ord = start_day + beat_int
    now_min = day_ord * 1440 + 12 * 60

    lord_id = str(span.get("lord_id") or span.get("pid") or "")
    if not lord_id:
        try:
            from db import span_engine
            lord_id = str(span_engine.player_id(conn) or "")
            if lord_id:
                span["lord_id"] = lord_id
        except Exception as exc:
            print(f"[span] resolve_beat player_id lookup skipped: {exc}")

    # Normalize (pur_id, target_id, slot_key) from flexible caller shapes
    if isinstance(slot, dict):
        pur_id = str(pursuit or slot.get("pursuit") or slot.get("id") or "").strip()
        target_id = str(target if target is not None else (slot.get("target") or "")).strip()
        slot_key = slot.get("slot", 0)
    elif isinstance(slot, int):
        slot_key = slot
        if pursuit is not None:
            pur_id = str(pursuit).strip()
            target_id = str(target or "").strip()
        elif actor == lord_id and isinstance(span.get("slots"), list) and 0 <= slot < len(span["slots"]):
            sdict = span["slots"][slot] or {}
            pur_id = str(sdict.get("pursuit") or sdict.get("id") or "").strip()
            target_id = str(sdict.get("target") or "").strip()
        elif isinstance(span.get("npc_picks"), dict) and actor in span["npc_picks"]:
            sdict = span["npc_picks"].get(actor) or {}
            pur_id = str(sdict.get("pursuit") or sdict.get("id") or "").strip()
            target_id = str(sdict.get("target") or "").strip()
        else:
            pur_id = ""
            target_id = str(target or "").strip()
    elif isinstance(slot, str):
        if slot in PURSUITS and pursuit is None:
            pur_id = slot
            target_id = str(target or "").strip()
            slot_key = 0
        else:
            pur_id = str(pursuit or slot).strip()
            target_id = str(target or "").strip()
            slot_key = slot
    else:
        pur_id = str(pursuit or "").strip()
        target_id = str(target or "").strip()
        slot_key = 0

    actual_id = _actual_pursuit_id(pur_id, actor, target_id, lord_id)
    spec = PURSUITS.get(actual_id)
    if not spec:
        print(f"[span] resolve_beat: unknown pursuit '{pur_id}' for {actor} — beat not rolled")
        return {
            "actor": actor,
            "slot": slot_key,
            "pursuit": pur_id,
            "actual_pursuit": actual_id,
            "target": target_id,
            "beat": beat_int,
            "skipped": True,
            "reason": "unknown pursuit",
            "line": "",
            "visible_to_lord": False,
        }

    actor_info = _char_info(conn, actor)
    if not actor_info or actor_info["is_dead"]:
        print(f"[span] resolve_beat({actual_id}): actor {actor} dead or missing — beat not rolled")
        return {
            "actor": actor,
            "slot": slot_key,
            "pursuit": pur_id,
            "actual_pursuit": actual_id,
            "target": target_id,
            "beat": beat_int,
            "skipped": True,
            "reason": "actor dead or missing",
            "line": "",
            "visible_to_lord": False,
        }
    if actor != lord_id and _has_prisoner_edge(conn, actor):
        print(f"[span] resolve_beat({actual_id}): actor {actor} is a prisoner — beat not rolled")
        return {
            "actor": actor,
            "slot": slot_key,
            "pursuit": pur_id,
            "actual_pursuit": actual_id,
            "target": target_id,
            "beat": beat_int,
            "skipped": True,
            "reason": "actor is a prisoner",
            "line": "",
            "visible_to_lord": False,
        }

    fort_id = str(span.get("fort_id") or _lord_fort_id(conn, lord_id or actor) or "")
    if fort_id and not span.get("fort_id"):
        span["fort_id"] = fort_id

    # F13b: when a slot's chosen target has died or left, skip that beat — never re-target
    if actual_id in _TARGETED_ALL_PURSUITS:
        t_info = _char_info(conn, target_id)
        if not t_info or t_info["is_dead"]:
            print(
                f"[span] resolve_beat({actual_id}): "
                f"target {target_id} died or is missing — beat not rolled"
            )
            return {
                "actor": actor,
                "slot": slot_key,
                "pursuit": pur_id,
                "actual_pursuit": actual_id,
                "target": target_id,
                "beat": beat_int,
                "skipped": True,
                "reason": "target dead or missing",
                "line": "",
                "visible_to_lord": False,
            }
        if actual_id != "win_favour" and fort_id:
            fort_present = set(_fort_souls(conn, fort_id))
            if fort_present and target_id not in fort_present:
                print(
                    f"[span] resolve_beat({actual_id}): "
                    f"target {target_id} left fort {fort_id} — beat not rolled"
                )
                return {
                    "actor": actor,
                    "slot": slot_key,
                    "pursuit": pur_id,
                    "actual_pursuit": actual_id,
                    "target": target_id,
                    "beat": beat_int,
                    "skipped": True,
                    "reason": "target absent from fort",
                    "line": "",
                    "visible_to_lord": False,
                }
        if actual_id in _ROMANCE_PURSUITS and _romance_blocked(conn, actor, target_id):
            print(
                f"[span] resolve_beat({actual_id}): "
                f"romance barred or fenced between {actor} and {target_id} — beat not rolled"
            )
            return {
                "actor": actor,
                "slot": slot_key,
                "pursuit": pur_id,
                "actual_pursuit": actual_id,
                "target": target_id,
                "beat": beat_int,
                "skipped": True,
                "reason": "romance barred",
                "line": "",
                "visible_to_lord": False,
            }

    if actual_id in _BABY_PURSUITS and actor == lord_id and spec.get("baby"):
        if _romance_blocked(conn, actor, target_id):
            return {
                "actor": actor, "slot": slot_key, "pursuit": pur_id, "actual_pursuit": actual_id,
                "target": target_id, "beat": beat_int, "skipped": True,
                "reason": "romance barred", "line": "", "visible_to_lord": False,
            }
        return _resolve_baby_beat(conn, span, actor, actual_id, slot_key, beat_int,
                                  target_id, spec, lord_id)

    die_key = f"span|{span_id}|{actor}|{slot_key}|{beat_int}"
    die = h01(die_key)

    effects: Dict[str, Any] = {}
    companions_out: List[str] = []

    if actual_id == "hunt":
        lord_dest = lord_id or actor
        pool = [
            c
            for c in (list(span.get("league") or []) or _fort_souls(conn, fort_id))
            if c != lord_dest
        ]
        ranked = sorted(pool, key=lambda c: (h01(f"{die_key}|hunt|{c}"), c))
        companions_out = ranked[:3]

    if spec.get("opens_thread") and spec.get("base") is None:
        p = 1.0
        terms = {"base": 1.0, "skill": 0.0}
        band, scheme_eff = _resolve_scheme_beat(
            conn,
            span,
            actor,
            fort_id,
            day_ord,
            spec,
            target_id=target_id,
            lord_id=lord_id,
        )
        effects.update(scheme_eff)
        if scheme_eff.get("target") and not target_id:
            target_id = str(scheme_eff["target"])
    else:
        p, terms = contest_for_pursuit(conn, actor, actual_id, target_id, lord_id=lord_id)
        margin = p - die
        band = band_of(margin, bool(spec.get("risky")))

    if band in (BAND_TRIUMPH, BAND_SUCCESS, BAND_MIXED):
        eff_branch = spec.get("success", {})
    elif band == BAND_FAILURE:
        eff_branch = spec.get("failure", {})
    else:
        eff_branch = {}

    # 1. Beat costs (win_favour gift from purse, feast gold from county TitleNode.gold)
    if actual_id == "win_favour":
        if actor == lord_id:
            want_gift = int(spec.get("lord_gift_pence_per_beat") or 0)
            if want_gift > 0 and target_id:
                try:
                    from db import purse
                    paid = purse.transfer(
                        conn,
                        (purse.CHAR, actor),
                        (purse.CHAR, target_id),
                        want_gift,
                        "span_win_favour",
                        partial=True,
                    )
                    effects["gift_pence"] = int(paid or 0)
                except Exception as exc:
                    print(f"[span] win_favour lord transfer skipped: {exc}")
            else:
                effects["gift_pence"] = 0
        else:
            pct = int(spec.get("npc_gold_pct") or 1)
            npc_gold = max(0, int(actor_info.get("gold") or 0))
            gift = (npc_gold * pct) // 100
            if gift > 0 and target_id:
                try:
                    from db import purse
                    paid = purse.transfer(
                        conn,
                        (purse.CHAR, actor),
                        (purse.CHAR, target_id),
                        gift,
                        "span_win_favour",
                        partial=True,
                    )
                    effects["gift_pence"] = int(paid or 0)
                except Exception as exc:
                    print(f"[span] win_favour NPC transfer skipped: {exc}")
    elif actual_id == "feast" and actor == lord_id:
        # scarcity P4 (v2.6): the Span's feast is the MODEST tier of the one feast
        # mechanic (db/feasts.py) - its coin (the pursuit's own 120d, clamped to what the
        # chest holds as before) AND its food out of the seat county's store. One cannot
        # buy a league by feasting every beat: the league's opinion gain is scaled by the
        # diminishing returns (halved, then quartered, inside ~90 days of the last feast).
        from db import feasts
        fres = feasts.span_feast(conn, actor, day_ord)
        effects["feast_pence"] = int(fres.get("paid") or 0)
        fmult = float(fres.get("mult") or 1.0)
        effects["feast_mult"] = fmult
        if fmult < 1.0 and "league_opinion_of_lord" in eff_branch:
            eff_branch = dict(eff_branch, league_opinion_of_lord=int(round(
                int(eff_branch["league_opinion_of_lord"]) * fmult)))

    # 2. Standard directional edge & self effects from eff_branch
    effects.update(
        _apply_effects_table(
            conn,
            span,
            actor,
            actor_info["roles"],
            actual_id,
            target_id,
            lord_id,
            fort_id,
            eff_branch,
            spec,
            band,
            days,
            start_day,
            day_ord,
            now_min,
            die_key,
            companions_out,
        )
    )

    # 3. Triumph-specific effects
    if band == BAND_TRIUMPH:
        if spec.get("triumph_queues_approach") and actor != lord_id:
            ft = span.setdefault("flirt_triumphs", [])
            if actor not in ft:
                ft.append(actor)
            effects["queued_approach"] = True

        triumph_spec = spec.get("triumph") or {}
        if triumph_spec.get("child_skill_plus_one"):
            try:
                from db import skills as _skills
                children = [
                    str(r[0])
                    for r in _rows(
                        conn,
                        "MATCH (p:Character {id: $pid})-[:IS_PARENT_OF]->(ch:Character) "
                        "WHERE coalesce(ch.is_dead, false) = false "
                        "RETURN ch.id ORDER BY ch.id",
                        {"pid": actor},
                    )
                    if r and r[0]
                ]
                if children:
                    ch_id = children[int(h01(f"{die_key}|child") * len(children)) % len(children)]
                    sk = _skills.SKILLS[int(h01(f"{die_key}|ch_skill") * len(_skills.SKILLS)) % len(_skills.SKILLS)]
                    _bump_char_skill_once(conn, span, ch_id, sk, delta=1, once_per_span=True)
                    effects["child_skill"] = {"cid": ch_id, "skill": sk}
            except Exception as exc:
                print(f"[span] family child_skill_plus_one skipped: {exc}")

        if "work_months_left" in triumph_spec:
            if not (triumph_spec.get("once_per_span") and span.get("works_triumph_used")):
                try:
                    from db import finance_works as fw, justice_engine
                    co_ids: List[str] = []
                    for tid in _titles_of(conn, actor):
                        for cid_co in fw._county_ids_of(conn, tid):
                            if cid_co and cid_co not in co_ids:
                                co_ids.append(str(cid_co))
                    if fort_id:
                        fc = justice_engine.county_of(conn, fort_id)
                        if fc and fc not in co_ids:
                            co_ids.append(str(fc))

                    best_choice = None
                    for co_id in co_ids:
                        blob = fw._county_blob(conn, co_id)
                        w = fw.works_of(blob)
                        candidates: List[dict] = []
                        act = w.get("active")
                        if isinstance(act, dict):
                            candidates.append(act)
                        for item in (w.get("works") if isinstance(w.get("works"), list) else []):
                            if isinstance(item, dict) and item not in candidates:
                                candidates.append(item)
                        for cand in candidates:
                            if "months_left" in cand and cand.get("months_left") is not None:
                                rem_score = float(cand.get("months_left") or 0)
                            elif cand.get("key") in fw.WORKS:
                                total_w = int(fw.WORKS[cand["key"]]["weeks"])
                                done_w = int(cand.get("weeks_done") or 0)
                                rem_score = float(max(0, total_w - done_w)) / 4.0
                            else:
                                rem_score = 0.0
                            if rem_score > 0 and (best_choice is None or rem_score > best_choice[0]):
                                best_choice = (rem_score, co_id, blob, w, cand)

                    if best_choice is not None:
                        _, co_id, blob, w, cand = best_choice
                        delta_months = int(triumph_spec.get("work_months_left") or -1)
                        if "months_left" in cand and cand.get("months_left") is not None:
                            cand["months_left"] = max(0, int(cand["months_left"]) + delta_months)
                        if cand.get("key") in fw.WORKS or "weeks_done" in cand:
                            cand["weeks_done"] = int(cand.get("weeks_done") or 0) + abs(delta_months) * 4
                        fw._save_works(conn, str(co_id), w, blob)
                        span["works_triumph_used"] = True
                        effects["work_months_left_delta"] = delta_months
                except Exception as exc:
                    print(f"[span] oversee_works triumph skipped: {exc}")

    # 4. Disaster-specific effects
    brawl_a = ""
    brawl_b = ""
    if band == BAND_DISASTER:
        dis_spec = spec.get("disaster") or {}
        if "to_actor" in dis_spec and target_id:
            effects.update(
                _apply_edge_dict(
                    conn,
                    span,
                    target_id,
                    actor,
                    dis_spec["to_actor"],
                    band,
                    days,
                    scale_values=False,
                )
            )
        if "temp_trait" in dis_spec:
            t_name = str(dis_spec["temp_trait"])
            t_days = int(dis_spec.get("temp_trait_days") or 14)
            try:
                if t_name == "Wounded":
                    from db import conditions
                    conditions.add(
                        conn,
                        actor,
                        "wound",
                        2,
                        now_min,
                        source="span",
                        hp_cost=0,
                    )
                else:
                    from db import temp_traits_engine
                    temp_traits_engine.add_temp_trait(
                        conn,
                        actor,
                        t_name,
                        t_days * 1440,
                        now_min,
                        source="span",
                    )
                effects["temp_trait"] = t_name
            except Exception as exc:
                print(f"[span] temp_trait({actor}, {t_name}) skipped: {exc}")
        if "deed" in dis_spec:
            deed_kind = str(dis_spec["deed"])
            if deed_kind == "slander":
                wits = tuple(_acquaintances_of_target(conn, fort_id, actor, target_id, 2, die_key))
                did = _record_span_deed(
                    conn,
                    "slander",
                    actor,
                    victim_id=target_id,
                    fort_id=fort_id,
                    now_min=now_min,
                    text="Caught speaking against a member of the household.",
                    witnesses=wits,
                )
                effects["deed_id"] = did
            elif deed_kind == "brawl":
                pid_here = _player_id(conn)
                excl = {c for c in (actor, lord_id, pid_here) if c}
                guests = [c for c in _fort_souls(conn, fort_id) if c not in excl]
                if not guests and actor and actor != pid_here:
                    guests = [actor]
                brawler = guests[0] if guests else ""
                brawl_b = (
                    guests[1]
                    if len(guests) > 1
                    else (target_id if (target_id and target_id not in (brawler, pid_here)) else "")
                )
                partner = (brawl_b,) if brawl_b else ()
                if brawler:
                    did = _record_span_deed(
                        conn,
                        "brawl",
                        brawler,
                        partner_ids=partner,
                        fort_id=fort_id,
                        now_min=now_min,
                        text="A drunken brawl broke out at the feast table.",
                    )
                    effects["deed_id"] = did
                if brawler and brawl_b and brawler != brawl_b:
                    try:
                        from db import fight as _fight_sp
                        _fight_sp.quick(
                            conn,
                            [brawler],
                            [brawl_b],
                            kind="brawl",
                            room_id="",
                            now_min=int(now_min),
                            aims={brawler: "hurt", brawl_b: "hurt"},
                            events_out=[],
                        )
                    except Exception as exc:
                        print(f"[span] feast brawl fight skipped: {exc}")

    # Past as Deeds D3 (R9): the lord's feast / hunt is a deed - ONE per
    # pursuit per Span (the flag lives in the span state), never one a beat.
    if actual_id in ("feast", "hunt") and lord_id and actor == lord_id:
        try:
            from db import life_deeds
            _gathered = list(companions_out) or (
                [c for c in _fort_souls(conn, fort_id) if c != lord_id][:10]
                if actual_id == "feast" else [])
            life_deeds.span_gathering(
                conn, span, actual_id, lord_id, fort_id, _gathered,
                now_min, pursuit=actual_id)
        except Exception as exc:
            print(f"[span] gathering deed skipped: {exc}")

    # Exertion on train/hunt when wounded or ill (conditions.note_exertion).
    if spec.get("exert"):
        try:
            from db import conditions as _cond_ex
            if _cond_ex.conditions_of(conn, actor):
                _cond_ex.note_exertion(conn, actor, int(day_ord))
                effects["exertion"] = True
        except Exception as exc:
            print(f"[span] note_exertion({actor}) skipped: {exc}")

    # Mark weekly effort full for Span-active souls so Wednesday's off-screen pass skips them.
    try:
        from db import endeavours as _end_mk
        _end_mk.mark_full(None, actor, _end_mk.week_of(day_ord), actual_id, conn=conn)
    except Exception:
        pass

    line, visible = _chronicle_line_for_beat(
        conn,
        lord_id,
        actor,
        pur_id,
        target_id,
        band,
        brawl_a=brawl_a,
        brawl_b=brawl_b,
        p=p,
    )

    print(f"[span] beat {actual_id} {actor} -> {target_id or '-'}: "
          f"p={round(float(p), 3)} die={round(float(die), 3)} band={band}")

    _edges = span.pop("_beat_edges", None)
    rec = {
        "actor": actor,
        "actor_is_lord": bool(lord_id and actor == lord_id),
        "regard": _regard_of_edges(lord_id, _edges),
        # bf1105 (user 11-04, debug): a household beat's feelings between the two souls, both
        # ways ([from, to, stat, net]) - the chronicle's House lines show them in debug
        "pair": ([] if (lord_id and actor == lord_id) else _pair_edges(lord_id, _edges)),
        "slot": slot_key,
        "pursuit": pur_id,
        "actual_pursuit": actual_id,
        "target": target_id,
        "beat": beat_int,
        "day": day_ord,
        "p": round(float(p), 4),
        "die": round(float(die), 4),
        "band": band,
        "terms": terms,
        "effects": effects,
        "companions": companions_out,
        "line": line,
        "visible_to_lord": visible,
        "skipped": False,
    }
    span.setdefault("beat_log", []).append(rec)
    return rec


# ---------------------------------------------------------------------------
# Home deed roll (`roll_home_deed`)
# ---------------------------------------------------------------------------

def roll_home_deed(conn, pid: str, span: dict, day_ord: int, now_min: int) -> Optional[dict]:
    """The lord's own settlement's night (plans/the-span.md §4): the overnight
    roll that off_screen_engine._day skips for his place (the live idle engine
    covers it in play), run through off_screen_engine.night_at — the SAME
    souls, kinds, weights, witnesses and deeds, capped at HOME_MAX_PER_NIGHT.
    The lord learns of a deed the way he learns of any: a witness who tells
    him, through the word door. Deeds aimed at the lord himself (gift, slight,
    chamber theft — span_tables.HOME_LORD_KINDS) wait on deed kinds that do not
    exist yet (OPEN_ITEMS)."""
    try:
        from db import off_screen_engine as ose, word
        place = word.lord_place(conn, pid)
        if not place:
            return None
        n = ose.night_at(conn, place, int(day_ord), max_deeds=HOME_MAX_PER_NIGHT)
        if not n:
            return None
        rec = {"day": int(day_ord), "place": place, "deeds": int(n),
               "lord_knows": False, "line": ""}
        span.setdefault("home_deeds", []).append(rec)
        return rec
    except Exception as exc:
        print(f"[span] roll_home_deed({day_ord}) skipped: {exc}")
        return None


# ---------------------------------------------------------------------------
# Span memories (`write_span_memories`)
# ---------------------------------------------------------------------------

def _char_raw_name(conn, cid: str) -> str:
    info = _char_info(conn, cid)
    return (info["name"] if info and info["name"] else "someone")


ASK_MEMORY_PURS = ("flirt", "befriend", "win_favour", "proselytise")


def keep_decision(conn, rec: dict, pick: Optional[dict] = None) -> bool:
    """A household soul's span pursuit, chosen and rolled, into the DECISION LEDGER (user 11-05):
    kind `pursuit`, data {pursuit, toward, outcome}, reason = the soul's own aim line when its
    model chose (the fallback pick has none). The lord's own slots are his, not a soul's
    decision. Never raises."""
    try:
        if not rec or rec.get("skipped") or rec.get("actor_is_lord"):
            return False
        actor = str(rec.get("actor") or "")
        if not actor:
            return False
        from db import decisions
        tgt = str(rec.get("target") or "")
        reason = ""
        if isinstance(pick, dict) and pick.get("source") == "model":
            reason = str(pick.get("aim") or "")
        return decisions.record(
            conn, actor, "pursuit",
            {"pursuit": rec.get("actual_pursuit") or rec.get("pursuit") or "",
             "toward": _char_raw_name(conn, tgt) if tgt else "",
             "outcome": str(rec.get("band") or "").replace("_", " ")},
            reason=reason, day=int(rec.get("day") or 0), minute=720)
    except Exception as exc:
        print(f"[span] pursuit not kept in the ledger: {exc}")
        return False


def write_span_memories(conn, pid: str, span: dict, now_min: int) -> int:
    """Write at most 1 `MemoryNode` per soul per span from `MEMORIES` (first person, by the
    span's net outcome per pair) and the lord's own from `LORD_SELF_MEMORIES`."""
    from db import memory_gen

    beat_log = list(span.get("beat_log") or [])
    if not beat_log:
        return 0

    lord_id = str(pid or span.get("lord_id") or span.get("pid") or "")
    fort_id = str(span.get("fort_id") or _lord_fort_id(conn, lord_id) or "")
    written_owners: set = set(span.get("memories_written") or ())
    count = 0

    start_day = int(span.get("start_day") or (int(now_min) // 1440))
    days = max(1, int(span.get("days") or 7))
    mid_day = start_day + (days // 2)
    try:
        mid_date = datetime.date.fromordinal(max(1, mid_day))
        season_str = _season_of_month(mid_date.month)
        year_str = str(mid_date.year)
    except Exception as exc:
        print(f"[span] write_span_memories date format skipped: {exc}")
        season_str = "autumn"
        year_str = "1066"
    # WHEN, as dates the model can lay against THE MOMENT (user 11-04: 'a week in the winter of
    # 1066' read as long ago when it was last week). Absolute dates only (db/when.py law: relative
    # words would go stale in a stored memory and break the cache split).
    when_str = f"in the {season_str} of {year_str}"
    try:
        _d0 = datetime.date.fromordinal(max(1, start_day))
        _d1 = datetime.date.fromordinal(max(1, start_day + days))
        if _d0.year != _d1.year:
            when_str = f"between {_d0.day} {_d0.strftime('%B')} {_d0.year} and {_d1.day} {_d1.strftime('%B')} {_d1.year}"
        elif _d0.month != _d1.month:
            when_str = f"between {_d0.day} {_d0.strftime('%B')} and {_d1.day} {_d1.strftime('%B')} {_d1.year}"
        else:
            when_str = f"between {_d0.day} and {_d1.day} {_d1.strftime('%B')} {_d1.year}"
    except Exception as exc:
        print(f"[span] write_span_memories when skipped: {exc}")

    def _emit(
        owner_id: str,
        actor_id: str,
        target_id: str,
        tmpl: str,
        about_id: Optional[str],
    ) -> bool:
        nonlocal count
        if not owner_id or owner_id in written_owners:
            return False
        if not str(tmpl or "").strip():
            return False        # a pursuit whose memory text is not written yet writes nothing
        oinfo = _char_info(conn, owner_id)
        if not oinfo or oinfo["is_dead"]:
            return False
        a_name = _char_raw_name(conn, actor_id) if actor_id else "someone"
        t_name = _char_raw_name(conn, target_id) if target_id else "someone"
        summary = tmpl.format(a=a_name, t=t_name, season=season_str, year=year_str, when=when_str,
                              stretch=stretch)
        eff_about = about_id if (about_id and about_id != owner_id) else None
        try:
            memory_gen.write_moment(
                conn,
                owner_id,
                summary,
                SPAN_MEMORY_IMPORTANCE,
                int(now_min),
                about_id=eff_about,
            )
            written_owners.add(owner_id)
            count += 1
            return True
        except Exception as exc:
            print(f"[span] write_moment({owner_id}) skipped: {exc}")
            return False

    # how long, as a soul says it (the memory is dated, so never 'this week')
    stretch = ("for a few days" if days <= 4 else "for a week" if days <= 9
               else "for a fortnight" if days <= 17 else "for a month" if days <= 45
               else "for a season")

    # ONE outcome per (who, what, toward whom) over the whole span: the net of its beats (a month
    # rolls four times; a week once). good > 0, mixed == 0, bad < 0. A disaster is remembered as
    # such. Every outcome is kept now - a cold week is remembered as surely as a warm one (11-03).
    score = {BAND_TRIUMPH: 2, BAND_SUCCESS: 1, BAND_MIXED: 0, BAND_FAILURE: -1, BAND_DISASTER: -2}
    groups: Dict[tuple, dict] = {}
    for rec in beat_log:
        if not isinstance(rec, dict) or rec.get("skipped"):
            continue
        raw_pur = str(rec.get("pursuit") or "")
        actual_pur = str(rec.get("actual_pursuit") or raw_pur or "")
        actor = str(rec.get("actor") or "")
        target = str(rec.get("target") or "")
        band = str(rec.get("band") or "")
        actor_is_lord = bool(
            rec.get("actor_is_lord") or (lord_id and actor == lord_id)
        )
        role_tag = "lord" if actor_is_lord else "npc"

        if not actor_is_lord and actual_pur in ("undermine", "undermine_found_out") and band == BAND_DISASTER:
            mem_pur = "undermine_found_out"
        elif actual_pur == "flirt_at_lord":
            mem_pur = "flirt"
        else:
            mem_pur = actual_pur or raw_pur
        key = (role_tag, mem_pur, actor, target)
        g = groups.get(key)
        if g is None:
            g = groups[key] = {"net": 0, "disaster": False, "companions": []}
        g["net"] += score.get(band, 0)
        g["disaster"] = g["disaster"] or band == BAND_DISASTER
        for c in rec.get("companions") or []:
            if c not in g["companions"]:
                g["companions"].append(c)

    for (role_tag, mem_pur, actor, target), g in groups.items():
        outcome = "good" if g["net"] > 0 else ("bad" if g["net"] < 0 else "mixed")
        rec = {"companions": g["companions"]}

        # the lord's own memory of his pursuits (one per span: _emit keeps one per owner)
        if role_tag == "lord" and mem_pur in LORD_SELF_MEMORIES:
            texts = LORD_SELF_MEMORIES[mem_pur]
            own = "found_out" if (g["disaster"] and "found_out" in texts) else outcome
            _emit(actor, actor, target, texts[own], about_id=target or None)

        mkey = (role_tag, mem_pur)
        if mkey not in MEMORIES:
            continue
        if mem_pur == "undermine_found_out" and not g["disaster"]:
            continue
        whose, texts = MEMORIES[mkey]
        tmpl = texts[outcome]
        if (role_tag == "npc" and whose == "target" and lord_id and target == lord_id
                and mem_pur in ASK_MEMORY_PURS):
            # ASKED OF THE LORD (11-04): his answer picks the outcome, so the memory waits for
            # it (all three texts kept on the span; span_api toward_answer writes one)
            if actor and actor != lord_id:
                fmt = dict(a=_char_raw_name(conn, actor), t=_char_raw_name(conn, target),
                           season=season_str, year=year_str, when=when_str, stretch=stretch)
                span.setdefault("ask_memories", {})[f"{actor}|{mem_pur}"] = {
                    "owner": target, "about": actor,
                    "texts": {k: v.format(**fmt) for k, v in texts.items()}}
            continue
        if whose == "target":
            if target and target != actor:
                _emit(target, actor, target, tmpl, about_id=actor)
        elif whose == "actor":
            if actor:
                _emit(actor, actor, target, tmpl, about_id=target or None)
        elif whose == "league":
            league_ids = list(span.get("league") or []) or _fort_souls(conn, fort_id)
            for lcid in league_ids:
                if lcid and str(lcid) != actor:
                    _emit(str(lcid), actor, target, tmpl, about_id=actor)
        elif whose == "kin":
            for kcid in sorted(_family_ids_of(conn, actor)):
                if kcid and str(kcid) != actor:
                    _emit(str(kcid), actor, target, tmpl, about_id=actor)
        elif whose == "companion":
            comps = list(rec.get("companions") or [])
            if not comps:
                comps = [
                    c
                    for c in (list(span.get("league") or []) or _fort_souls(conn, fort_id))
                    if c != actor
                ][:3]
            for ccid in comps:
                if ccid and str(ccid) != actor:
                    _emit(str(ccid), actor, target, tmpl, about_id=actor)

    span["memories_written"] = sorted(written_owners)
    return count


# ---------------------------------------------------------------------------
# Chronicle sections & closing paragraph (`CHRONICLE_SYS`, `CHRONICLE_CALL`)
# ---------------------------------------------------------------------------

REGARD_PER_BEAT = 8
REGARD_PER_LINE = 8


def _pair_edges(lord_id: str, edges) -> List[list]:
    """[[from, to, stat, net]] for a household beat's edges between souls neither of whom is
    the lord, largest first, at most REGARD_PER_BEAT (bf1105 debug)."""
    net: Dict[Tuple[str, str, str], int] = {}
    for e in edges or []:
        try:
            frm, to, stat, delta = e[0], e[1], e[2], int(e[3])
        except (IndexError, TypeError, ValueError):
            continue
        if not frm or not to or not delta or lord_id in (frm, to):
            continue
        net[(frm, to, stat)] = net.get((frm, to, stat), 0) + delta
    rows = [[f, t, st, d] for (f, t, st), d in net.items() if d]
    rows.sort(key=lambda r: (-abs(r[3]), r[0], r[1], r[2]))
    return rows[:REGARD_PER_BEAT]


def chronicle_house_lines(conn, span: dict) -> List[dict]:
    """[{line, pair: [{from, to, stat, delta}]}] for the House lines (debug, bf1105): the net
    feelings each line's beats moved between the two souls, names as the lord knows them.
    Only lines with something to show; at most 12."""
    lord_id = str(span.get("lord_id") or span.get("pid") or "")
    order: List[str] = []
    per: Dict[str, Dict[Tuple[str, str, str], int]] = {}
    for rec in span.get("beat_log") or []:
        if not isinstance(rec, dict) or rec.get("skipped") or rec.get("actor_is_lord"):
            continue
        line = str(rec.get("line") or "").strip()
        if not line or not rec.get("visible_to_lord", True) or not rec.get("pair"):
            continue
        if line not in per:
            per[line] = {}
            order.append(line)
        for f, t, st, d in rec.get("pair") or []:
            per[line][(f, t, st)] = per[line].get((f, t, st), 0) + int(d)
    try:
        fam_ids = _family_ids_of(conn, lord_id)
    except Exception:
        fam_ids = None
    names: Dict[str, str] = {}

    def nm(cid):
        if cid not in names:
            try:
                names[cid] = _lord_perceived_name(conn, lord_id, cid, fam_ids=fam_ids) or "someone"
            except Exception:
                names[cid] = "someone"
        return names[cid]

    out = []
    for line in order:
        moves = [{"from": nm(f), "to": nm(t), "stat": st, "delta": d}
                 for (f, t, st), d in sorted(per[line].items(), key=lambda kv: -abs(kv[1])) if d]
        if moves:
            out.append({"line": line, "pair": moves[:4]})
    return out[:12]


def _regard_of_edges(lord_id: str, edges) -> List[list]:
    """[[cid, stat, net delta]] for one beat, largest first, at most
    REGARD_PER_BEAT (the beat log is trimmed under a 16 KB state, so a feast
    touching a whole hall must not bloat it). The soul is the other party of
    the edge: whose regard moved, or whom the lord's own regard moved toward."""
    net: Dict[Tuple[str, str], int] = {}
    for e in edges or []:
        try:
            frm, to, stat, delta = e[0], e[1], e[2], int(e[3])
        except (IndexError, TypeError, ValueError):
            continue
        soul = to if (lord_id and frm == lord_id) else frm
        if not soul or soul == lord_id or not delta:
            continue
        net[(soul, stat)] = net.get((soul, stat), 0) + delta
    rows = [[c, st, d] for (c, st), d in net.items() if d]
    rows.sort(key=lambda r: (-abs(r[2]), r[0], r[1]))
    return rows[:REGARD_PER_BEAT]


def chronicle_pursuit_lines(conn, span: dict) -> List[dict]:
    """The Chronicle's pursuit lines WITH the regard each earned:
    [{line, regard: [{cid, name, stat, delta}], regard_more}], in the order
    and with the same filter as build_chronicle_sections' `pursuits` (one
    entry per distinct line). Net per soul per stat over the span, only
    non-zero, largest first, at most REGARD_PER_LINE with `regard_more`
    counting the rest. Names as the lord knows them (_lord_perceived_name)."""
    lord_id = str(span.get("lord_id") or span.get("pid") or "")
    order: List[str] = []
    per_line: Dict[str, Dict[Tuple[str, str], int]] = {}
    for rec in span.get("beat_log") or []:
        if not isinstance(rec, dict) or rec.get("skipped"):
            continue
        line = str(rec.get("line") or "").strip()
        if not line or not rec.get("visible_to_lord", True) or not rec.get("actor_is_lord"):
            continue
        if line not in per_line:
            order.append(line)
            per_line[line] = {}
        for r in rec.get("regard") or []:
            try:
                key = (str(r[0]), str(r[1]))
                per_line[line][key] = per_line[line].get(key, 0) + int(r[2])
            except (IndexError, TypeError, ValueError):
                continue
    fam_ids = None
    try:
        fam_ids = _family_ids_of(conn, lord_id) if lord_id else None
    except Exception:
        fam_ids = None
    out: List[dict] = []
    for line in order:
        rows = [(c, st, d) for (c, st), d in per_line[line].items() if d]
        rows.sort(key=lambda r: (-abs(r[2]), r[0], r[1]))
        shown = []
        for c, st, d in rows[:REGARD_PER_LINE]:
            shown.append({"cid": c,
                          "name": _lord_perceived_name(conn, lord_id, c, fam_ids=fam_ids),
                          "stat": st, "delta": int(d)})
        out.append({"line": line, "regard": shown,
                    "regard_more": max(0, len(rows) - REGARD_PER_LINE)})
    return out


# TOWARD YOU (user 11-04: "in the results page, can you show if anyone else's choices
# picked me and the results of their actions?"). What a household soul set themselves to
# with the lord as its object, as the lord would put it, and how it went for them (the net
# of the span's beats, as the memories reckon it). Narration, not a voice. A secret pursuit
# (undermine, scheme) is told only when it was found out - its beat says so (visible).
TOWARD_LORD_TEXT = {
    "befriend": "sought your friendship",
    "win_favour": "set out to win your favour",
    "flirt_at_lord": "sought your company and flirted with you",
    "flirt": "sought your company and flirted with you",
    "court": "courted you",
    "proselytise": "preached their faith to you",
    "seek_advancement": "sought your ear for their advancement",
    "petition": "sought your ear with a petition",
    "undermine": "was found sowing tales against you",
}
TOWARD_LORD_SECRET = ("undermine", "scheme")
TOWARD_LORD_OUTCOME = {   # net score -> how it went for them
    2: "and it went very well for them",
    1: "and it went well for them",
    0: "with mixed fortune",
    -1: "but it came to little",
    -2: "and it went badly for them",
}


# THE LORD IS ASKED (user 11-04): the lord's own regard toward people is zeros, so what a soul
# spent the span ON him is not told "how it went" - the chronicle asks HIM how he took it, and his
# answer is the outcome. Askable pursuits -> the three answers' labels (fixed narration).
TOWARD_ASK_CHOICES = {
    "flirt_at_lord": ("I welcomed it", "I let it pass", "I turned it aside"),
    "flirt": ("I welcomed it", "I let it pass", "I turned it aside"),
    "court": ("I welcomed it", "I let it pass", "I turned it aside"),
    "befriend": ("I warmed to them", "Civil, no more", "I kept them at a distance"),
    "win_favour": ("I warmed to them", "Civil, no more", "I kept them at a distance"),
    "proselytise": ("I listened gladly", "I heard them out", "I would have none of it"),
}
TOWARD_ASK_IDS = ("welcome", "pass", "rebuff")
TOWARD_ASK_ROMANTIC = ("flirt_at_lord", "flirt", "court")
# the MEMORIES key a pursuit is remembered under (flirt_at_lord is a flirt)
_TOWARD_MEM_PUR = {"flirt_at_lord": "flirt"}


def _toward_groups(conn, span: dict):
    """[(actor, pursuit, net_avg_score, name, day)] one per (soul, pursuit) aimed at the lord,
    in day order; secret pursuits only when found out. Name as the lord knows them."""
    lord_id = str(span.get("lord_id") or span.get("pid") or "")
    if not lord_id:
        return []
    score = {BAND_TRIUMPH: 2, BAND_SUCCESS: 1, BAND_MIXED: 0, BAND_FAILURE: -1, BAND_DISASTER: -2}
    groups: Dict[tuple, dict] = {}
    for rec in span.get("beat_log") or []:
        if not isinstance(rec, dict) or rec.get("skipped") or rec.get("actor_is_lord"):
            continue
        if str(rec.get("target") or "") != lord_id:
            continue
        pur = str(rec.get("actual_pursuit") or rec.get("pursuit") or "")
        if pur not in TOWARD_LORD_TEXT:
            continue
        if pur in TOWARD_LORD_SECRET and not rec.get("visible_to_lord"):
            continue
        actor = str(rec.get("actor") or "")
        g = groups.setdefault((actor, pur), {"net": 0, "n": 0, "day": int(rec.get("day") or 0)})
        g["net"] += score.get(str(rec.get("band") or ""), 0)
        g["n"] += 1
    if not groups:
        return []
    try:
        fam_ids = _family_ids_of(conn, lord_id)
    except Exception:
        fam_ids = None
    out = []
    for (actor, pur), g in sorted(groups.items(), key=lambda kv: kv[1]["day"]):
        try:
            name = _lord_perceived_name(conn, lord_id, actor, fam_ids=fam_ids) or "someone"
        except Exception:
            name = "someone"
        name = name[:1].upper() + name[1:]
        net = max(-2, min(2, int(round(g["net"] / max(1, g["n"])))))
        out.append((actor, pur, net, name, g["day"], g["n"]))
    return out


def toward_lord_lines(conn, span: dict) -> List[str]:
    """One line per (soul, pursuit) whose object was the lord, that is NOT asked of him (an
    askable one is a toward_lord_asks entry instead): who (as he knows them), what, and how it
    went - the net of their beats. Secret pursuits only when found out."""
    out = []
    for actor, pur, net, name, _day, _n in _toward_groups(conn, span):
        if pur in TOWARD_ASK_CHOICES:
            continue
        what = TOWARD_LORD_TEXT[pur]
        if pur in TOWARD_LORD_SECRET:
            out.append(f"{name} {what}.")
            continue
        out.append(f"{name} {what}, {TOWARD_LORD_OUTCOME[net]}.")
    return out


def toward_lord_asks(conn, span: dict) -> List[dict]:
    """The askable groups as structured asks (no outcome told): the lord answers how he took it.
    Carries the answers already given (span['toward_answers'] {key: choice}) and the private
    `_lord`/`_mem` (the deferred memory texts) the answer needs; clients get public_ask()."""
    lord_id = str(span.get("lord_id") or span.get("pid") or "")
    sid = str(span.get("id") or "")
    answers = span.get("toward_answers") or {}
    mems = span.get("ask_memories") or {}
    out = []
    for actor, pur, _net, name, _day, n_beats in _toward_groups(conn, span):
        labels = TOWARD_ASK_CHOICES.get(pur)
        if not labels:
            continue
        key = f"{sid}|{actor}|{pur}"
        ask = {"key": key, "actor": actor, "name": name, "pursuit": pur,
               "line": f"{name} {TOWARD_LORD_TEXT[pur]}.",
               "choices": [{"id": i, "label": l} for i, l in zip(TOWARD_ASK_IDS, labels)],
               "answered": answers.get(key),
               "_lord": lord_id,
               # one beat per week the soul spent on him: his answer moves their heart that many
               # times (apply_toward_answer); the span's days feed span_tables.scaled
               "_beats": int(n_beats), "_days": max(1, int(span.get("days") or 7))}
        m = mems.get(f"{actor}|{_TOWARD_MEM_PUR.get(pur, pur)}")
        if m:
            ask["_mem"] = m
        out.append(ask)
    return out


def public_ask(ask: dict) -> dict:
    """The ask as a client sees it (private `_` keys dropped)."""
    return {k: v for k, v in ask.items() if not str(k).startswith("_")}


def write_ask_memory(conn, ask: dict, outcome_id: str, now_min: int) -> bool:
    """The deferred memory of an asked pursuit, in the outcome the lord's answer chose
    (welcome -> good, pass -> mixed, rebuff -> bad), through the same writer as the others.
    Owner: whoever MEMORIES' `target` is (the lord), about the actor. None for a dead actor."""
    m = ask.get("_mem")
    if not isinstance(m, dict):
        return False
    owner = str(m.get("owner") or "")
    text = (m.get("texts") or {}).get(
        {"welcome": "good", "pass": "mixed", "rebuff": "bad"}.get(outcome_id, "mixed"))
    if not owner or not text:
        return False
    actor = str(ask.get("actor") or "")
    ainfo = _char_info(conn, actor)
    oinfo = _char_info(conn, owner)
    if not ainfo or ainfo["is_dead"] or not oinfo or oinfo["is_dead"]:
        return False
    from db import memory_gen
    try:
        memory_gen.write_moment(conn, owner, text, SPAN_MEMORY_IMPORTANCE, int(now_min),
                                about_id=actor if actor != owner else None)
        return True
    except Exception as exc:
        print(f"[span] write_ask_memory({owner}) skipped: {exc}")
        return False


def build_chronicle_sections(span: dict) -> Dict[str, List[str]]:
    """Build the four Chronicle bullet sections (`pursuits`, `house`, `realm`, `world`)."""
    pursuits_lines: List[str] = []
    house_lines: List[str] = []
    realm_lines: List[str] = []
    world_lines: List[str] = []

    lord_id = str(span.get("lord_id") or span.get("pid") or "")
    for rec in span.get("beat_log") or []:
        if not isinstance(rec, dict) or rec.get("skipped"):
            continue
        line = str(rec.get("line") or "").strip()
        if not line or not rec.get("visible_to_lord", True):
            continue
        if rec.get("actor_is_lord"):
            if line not in pursuits_lines:
                pursuits_lines.append(line)
        elif lord_id and str(rec.get("target") or "") == lord_id \
                and str(rec.get("actual_pursuit") or rec.get("pursuit") or "") in TOWARD_LORD_TEXT:
            continue        # told on its own page, with how it went (toward_lord_lines)
        else:
            if line not in house_lines:
                house_lines.append(line)

    for hd in span.get("home_deeds") or []:
        if isinstance(hd, dict) and hd.get("lord_knows") and hd.get("line"):
            hline = str(hd["line"]).strip()
            if hline and hline not in house_lines:
                house_lines.append(hline)

    # bf1107 F-LETTER-1 (user 11-06 'I want to see all letters that come in'): the letters
    # that reached the lord's desk while the days turned.
    for li in span.get("letters_in") or []:
        if not isinstance(li, dict):
            continue
        who = str(li.get("from") or "someone").strip() or "someone"
        lline = f"A letter from {who} reached your desk."
        if lline not in house_lines:
            house_lines.append(lline)

    for n in span.get("news") or []:
        if isinstance(n, dict) and n.get("kind") == "vampire_frenzy":
            ntxt = str(n.get("text") or "").strip()[:160]
            if ntxt and ntxt not in house_lines:
                house_lines.append(ntxt)

    for hl in span.get("headlines") or []:
        txt = str(hl.get("text") if isinstance(hl, dict) else hl or "").strip()
        if not txt:
            continue
        if isinstance(hl, dict) and hl.get("house"):
            if txt not in house_lines:
                house_lines.append(txt)
            continue
        if txt in pursuits_lines or txt in house_lines:
            continue
        low = txt.lower()
        if any(w in low for w in ("kingdom", "duchy", "pope", "crusade", "realm", "king ", "duke ")):
            if txt not in world_lines:
                world_lines.append(txt)
        else:
            if txt not in realm_lines:
                realm_lines.append(txt)

    return {
        "pursuits": pursuits_lines,
        "house": house_lines,
        "realm": realm_lines,
        "world": world_lines,
    }


def _season_of_month(month: int) -> str:
    if month in (12, 1, 2):
        return "winter"
    if month in (3, 4, 5):
        return "spring"
    if month in (6, 7, 8):
        return "summer"
    return "autumn"


def chronicle_paragraph(
    client: Any,
    facts: Any = None,
    *,
    lord_style: str = "",
    fort_name: str = "",
    dates_str: str = "",
    season_str: str = "",
) -> str:
    """Call `client.chat.completions.create` using `CHRONICLE_SYS` and `CHRONICLE_CALL`."""
    import json
    import os

    if client is None:
        return ""
    if os.environ.get("SOVEREIGN_NO_LLM") == "1" and getattr(
        type(client), "__module__", ""
    ).startswith("openai"):
        return ""

    bullets: List[str] = []
    if isinstance(facts, dict):
        for key in ("pursuits", "house", "realm", "world"):
            for b in facts.get(key) or []:
                if b and b not in bullets:
                    bullets.append(str(b))
    elif isinstance(facts, (list, tuple)):
        for b in facts:
            if b and b not in bullets:
                bullets.append(str(b))

    if not bullets:
        return ""

    header_lines: List[str] = []
    if lord_style or fort_name:
        who = lord_style or "The Lord"
        where = f" at {fort_name}" if fort_name else ""
        header_lines.append(f"Lord: {who}{where}")
    if dates_str:
        s_part = f" ({season_str})" if season_str else ""
        header_lines.append(f"Dates: {dates_str}{s_part}")
    header_lines.append("Events:")
    header_lines.extend(f"- {b}" for b in bullets[:20])
    user_prompt = "\n".join(header_lines)

    try:
        import llm_util
        resp = client.chat.completions.create(
            model="default",
            messages=[
                {"role": "system", "content": CHRONICLE_SYS},
                {"role": "user", "content": user_prompt},
            ],
            max_tokens=int(CHRONICLE_CALL["max_tokens"]),
            temperature=CHRONICLE_CALL["temperature"],
            timeout=40,
            extra_body={"thinking_budget_tokens": 0},
            response_format={"type": "json_object"},
        )
        msg = resp.choices[0].message
        raw_text = str(getattr(msg, "content", "") or "")
        block_str = llm_util.extract_json_block(raw_text)
        if not block_str:
            return ""
        parsed = json.loads(block_str)
        if not isinstance(parsed, dict):
            return ""
        para = parsed.get("paragraph")
        return str(para).strip() if isinstance(para, str) else ""
    except Exception as exc:
        print(f"[span] chronicle_paragraph skipped: {exc}")
        return ""


def generate_chronicle_paragraph(
    conn,
    pid: str,
    span: dict,
    sections: Dict[str, List[str]],
    client: Any = None,
) -> str:
    """Format span header metadata and invoke `chronicle_paragraph`."""
    import os
    if client is None and os.environ.get("SOVEREIGN_NO_LLM") != "1":
        try:
            import tick_engine
            client = getattr(tick_engine, "_ai_client", None)
        except Exception as exc:
            print(f"[span] generate_chronicle_paragraph tick_engine client skipped: {exc}")

    if client is None:
        return ""

    start_day = int(span.get("start_day") or 0)
    days_done = max(1, int(span.get("done") or span.get("days_done") or 1))
    end_day = start_day + days_done
    try:
        s_date = datetime.date.fromordinal(max(1, start_day))
        e_date = datetime.date.fromordinal(max(1, end_day))
        dates_str = (
            f"{s_date.day} {s_date.strftime('%B')} – "
            f"{e_date.day} {e_date.strftime('%B %Y')}"
        )
        season_str = _season_of_month(e_date.month)
    except Exception as exc:
        print(f"[span] generate_chronicle_paragraph date format skipped: {exc}")
        dates_str = f"{days_done} days"
        season_str = "autumn"

    lord_info = _char_info(conn, pid) if pid else None
    lord_style = lord_info["name"] if lord_info and lord_info["name"] else "The Lord"
    fort_id = str(span.get("fort_id") or _lord_fort_id(conn, pid) or "")
    fort_name = "the keep"
    if fort_id:
        try:
            frow = _one(
                conn,
                "MATCH (l:LocationNode {id: $fid}) RETURN l.name ORDER BY l.id LIMIT 1",
                {"fid": fort_id},
            )
            if frow and frow[0]:
                fort_name = str(frow[0])
        except Exception as exc:
            print(f"[span] generate_chronicle_paragraph fort_name skipped: {exc}")

    return chronicle_paragraph(
        client,
        sections,
        lord_style=lord_style,
        fort_name=fort_name,
        dates_str=dates_str,
        season_str=season_str,
    )

