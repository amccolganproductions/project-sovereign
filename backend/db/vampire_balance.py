"""vampire_balance.py — natural caution, regard gates, and prey fitness for NPC vampires.

Replaces rigid 30d/14d/60d/7d cooldown timers and opaque caps with world-grounded
mechanisms applied ONLY on idle_engine's NPC feed lane (the player is exempt):

  * Natural caution (`heat_active`): an NPC vampire lies low (sleepers only,
    no lethal kills) whenever an open `murder` or `bite` CaseNode or an active
    hue-and-cry runs in its place.
  * Prey fitness (`prey_block` / `unfit_prey`): skips already-bitten or weak
    (< PREY_MIN_HEALTH) souls.
  * Natural turning gate (`can_turn_target`, OI-3696): an NPC vampire turns a
    soul ONLY when not Lunatic/berserk AND trust > 70 AND opinion > 70 AND
    esteem_effective >= virtues.ADMIRE_ESTEEM (25).
  * Consensual partner test (`willing_partner`): trusted/bonded partners for
    Compassionate/Kind vampires preferring consensual `ask_drink`.
"""
import json
from collections import Counter

PREY_MIN_HEALTH = 50
TURN_MIN_TRUST = 70
TURN_MIN_OPINION = 70
KILL_DISLIKE_OPINION = -25
PARTNER_MIN_TRUST = 50
PARTNER_MIN_OPINION = 40

DAY_MIN = 1440
BLOOD_MAD_KEY = "blood_mad_until"
LAST_KILL_KEY = "last_kill_min"
LAST_TURN_KEY = "last_turn_min"

BITE_SOURCE = "bite"
BITE_MARKS = ("Wounded", "Drained")
OPEN_CASE_STATES = ("grievance", "inquiry", "accused", "bound_over", "tried")
HEAT_CRIMES = ("murder", "bite")

G3_BITTEN = "G3_bitten"
G3_HEALTH = "G3_health"
G4_BERSERK = "G4_berserk"
G4_LUNATIC = "G4_lunatic"
G4_REGARD = "G4_regard"
G5 = "G5_berserk_drains"
G6 = "G6_lie_low"
G_HEAT = "G_heat_caution"

STATS = Counter()


# ---------------------------------------------------------------------------
# pure
# ---------------------------------------------------------------------------

def sheet_of(raw):
    """The physique JSON as a dict ({} when there is none)."""
    if isinstance(raw, dict):
        return raw
    if not raw:
        return {}
    try:
        p = json.loads(raw)
    except (TypeError, ValueError):
        return {}
    return p if isinstance(p, dict) else {}


def is_berserk(sheet, now_min):
    """In the berserk week: `blood_mad_until` still ahead."""
    until = sheet_of(sheet).get(BLOOD_MAD_KEY)
    try:
        return until is not None and int(until) > int(now_min)
    except (TypeError, ValueError):
        return False


def _admire_esteem_floor():
    try:
        from db import virtues as _virt
        return int(getattr(_virt, "ADMIRE_ESTEEM", 25))
    except Exception:
        return 25


def kill_block(*, berserk=False, heat=None, **_kwargs):
    """Why an NPC vampire may NOT kill now (berserk week or active heat), or None."""
    if berserk:
        return G5
    if heat:
        return G_HEAT
    return None


def can_turn_target(regard, *, biter_traits=None, berserk=False):
    """Natural turning gate (OI-3696): None when allowed, else reason string.
    Requires not berserk, not Lunatic, trust > 70, opinion > 70, and
    esteem_effective >= virtues.ADMIRE_ESTEEM (25)."""
    if berserk:
        return G4_BERSERK
    if "Lunatic" in set(biter_traits or ()):
        return G4_LUNATIC
    r = regard or {}
    if (int(r.get("trust", 0)) > TURN_MIN_TRUST
            and int(r.get("opinion", 0)) > TURN_MIN_OPINION
            and int(r.get("esteem_eff", 0)) >= _admire_esteem_floor()):
        return None
    return G4_REGARD


def turn_block(*, berserk=False, biter_traits=None, regard=None, **_kwargs):
    """Why an NPC vampire may NOT turn this target now, or None."""
    return can_turn_target(regard, biter_traits=biter_traits, berserk=berserk)


def allowed_kind(kind, facts, now_min):
    """(kind, reason): the kind natural caution & regard allow. A blocked kill
    or turn becomes a drain; a drain is always allowed."""
    f = facts or {}
    if kind == "kill":
        why = kill_block(berserk=bool(f.get("berserk")), heat=f.get("heat"))
    elif kind == "turn":
        why = turn_block(berserk=bool(f.get("berserk")),
                         biter_traits=f.get("biter_traits"),
                         regard=f.get("regard"))
    else:
        return kind, None
    if why:
        STATS[why] += 1
        return "drain", why
    return kind, None


def prey_block(health, temp_traits, now_min):
    """Why this soul is not prey (already bite-marked or too weak), or None."""
    items = temp_traits
    if isinstance(items, str):
        try:
            items = json.loads(items) if items else []
        except (TypeError, ValueError):
            items = []
    for t in items or ():
        if not isinstance(t, dict):
            continue
        if t.get("trait") in BITE_MARKS and t.get("source") == BITE_SOURCE:
            try:
                if int(t.get("until_min") or 0) > int(now_min):
                    return G3_BITTEN
            except (TypeError, ValueError):
                continue
    try:
        if health is not None and 0 < int(health) < PREY_MIN_HEALTH:
            return G3_HEALTH
    except (TypeError, ValueError):
        pass
    return None


# ---------------------------------------------------------------------------
# graph reads (fail soft)
# ---------------------------------------------------------------------------

def _rows(conn, q, p=None):
    res = conn.execute(q, p or {})
    out = []
    while res.has_next():
        out.append(res.get_next())
    return out


def own_sheet(conn, cid):
    try:
        r = _rows(conn, "MATCH (c:Character {id: $id}) RETURN c.physique",
                  {"id": cid})
        return sheet_of(r[0][0]) if r else {}
    except Exception as exc:
        print(f"[vampire-balance] sheet read skipped for {cid}: {exc}")
        return {}


def heat_active(conn, cid, fort_id, now_min):
    """Natural caution check: returns 'hue' if an active hue-and-cry runs for
    this vampire or in its place, 'open_case' if an open murder/bite CaseNode
    stands in its place, else None."""
    now_i = int(now_min or 0)
    try:
        from db import crime_actions as _ca
        for q, rec in (getattr(_ca, "_hue", None) or {}).items():
            if not isinstance(rec, dict) or int(rec.get("until") or 0) < now_i:
                continue
            if q == cid or (fort_id and rec.get("fort") == fort_id):
                return "hue"
    except Exception:
        pass
    if conn is None or not fort_id:
        return None
    county = ""
    try:
        from db import justice_engine as _je
        county = str(_je.county_of(conn, fort_id) or "")
    except Exception:
        county = ""
    try:
        r = _rows(
            conn,
            "MATCH (k:CaseNode) WHERE k.crime IN $crimes AND k.state IN $states "
            "AND (k.fort_id = $place OR ($county <> '' AND k.county_id = $county)) "
            "RETURN k.id ORDER BY k.id LIMIT 1",
            {"crimes": list(HEAT_CRIMES), "states": list(OPEN_CASE_STATES),
             "place": str(fort_id), "county": county},
        )
        if r:
            return "open_case"
    except Exception as exc:
        print(f"[vampire-balance] heat case read skipped: {exc}")
    return None


def lying_low(conn_or_heat, cid=None, fort_id=None, now_min=0):
    """True when active heat (open murder/bite CaseNode or hue in this place)
    makes the vampire lie low and take only sleepers."""
    if cid is None:
        return bool(conn_or_heat) if isinstance(conn_or_heat, str) else False
    return bool(heat_active(conn_or_heat, cid, fort_id, now_min))


def target_regard(conn, a_cid, b_cid):
    """Directed regard of `a_cid` toward `b_cid`: trust, opinion, effective
    esteem (virtues.esteem_effective), rival flag, and lover/spouse bond."""
    out = {"trust": 0, "opinion": 0, "esteem_eff": 0, "rival": False, "bonded": False}
    if conn is None or not a_cid or not b_cid or a_cid == b_cid:
        return out
    params = {"a": a_cid, "b": b_cid}
    for rel, key in (("TRUST_OF", "trust"), ("OPINION_OF", "opinion")):
        try:
            r = _rows(conn,
                      f"MATCH (a:Character {{id: $a}})-[r:{rel}]->(b:Character {{id: $b}}) "
                      "RETURN r.score ORDER BY r.score DESC LIMIT 1", params)
            if r and r[0][0] is not None:
                out[key] = int(r[0][0])
        except Exception:
            pass
    try:
        from db import virtues as _virt
        er = _virt.esteem_row(conn, a_cid, b_cid)
        out["esteem_eff"] = int(_virt.esteem_effective(er.get("score", 0),
                                                       er.get("reproach", False)))
    except Exception:
        pass
    try:
        out["rival"] = bool(_rows(
            conn, "MATCH (a:Character {id: $a})-[:IS_RIVAL]-(b:Character {id: $b}) "
                  "RETURN b.id ORDER BY b.id LIMIT 1", params))
    except Exception:
        pass
    try:
        out["bonded"] = bool(
            _rows(conn, "MATCH (a:Character {id: $a})-[:IS_LOVER]-(b:Character {id: $b}) "
                        "RETURN b.id ORDER BY b.id LIMIT 1", params)
            or _rows(conn, "MATCH (a:Character {id: $a})-[:MARRIED_TO]-(b:Character {id: $b}) "
                           "RETURN b.id ORDER BY b.id LIMIT 1", params))
    except Exception:
        pass
    return out


def willing_partner(conn, biter_cid, cand_cid, regard=None):
    """True when `cand_cid` trusts/cares for `biter_cid` enough to consent to
    a gentle `ask_drink` (checked from the mortal partner's perspective)."""
    if conn is None or not biter_cid or not cand_cid or biter_cid == cand_cid:
        return False
    r = regard if isinstance(regard, dict) else target_regard(conn, cand_cid, biter_cid)
    if r.get("rival"):
        return False
    knows = False
    try:
        from db import handshake as _hs
        knows = bool(_hs.knows_vampire(conn, cand_cid, biter_cid))
    except Exception:
        knows = False
    op, tr, bonded = int(r.get("opinion", 0)), int(r.get("trust", 0)), bool(r.get("bonded"))
    if knows and ((bonded and op >= 30) or (tr >= PARTNER_MIN_TRUST and op >= PARTNER_MIN_OPINION)):
        return True
    return bool(bonded and tr >= 60 and op >= 50)


def facts(conn, cid, fort_id, kind, now_min, *, target_cid=None, biter_traits=None):
    """Natural caution & regard facts needed for `allowed_kind`."""
    out = {}
    if kind not in ("kill", "turn"):
        return out
    sheet = own_sheet(conn, cid)
    out["berserk"] = is_berserk(sheet, now_min)
    if kind == "kill":
        out["heat"] = heat_active(conn, cid, fort_id, now_min)
    else:
        out["biter_traits"] = biter_traits
        out["regard"] = target_regard(conn, cid, target_cid) if target_cid else {}
    return out


def guard_kind(conn, cid, fort_id, kind, now_min, *, target_cid=None,
               biter_traits=None):
    """The feed lane's one call: downgrades blocked kill/turn to drain."""
    if kind not in ("kill", "turn"):
        return kind
    got, why = allowed_kind(
        kind,
        facts(conn, cid, fort_id, kind, now_min,
              target_cid=target_cid, biter_traits=biter_traits),
        now_min,
    )
    if why:
        print(f"[vampire-balance] {cid}: {kind} -> {got} ({why})")
    return got


def unfit_prey(conn, cids, now_min):
    """{cid: reason} for every soul among `cids` that is already bitten or weak."""
    cids = sorted({c for c in cids if c})
    if not cids:
        return {}
    try:
        rows = _rows(conn,
                     "MATCH (c:Character) WHERE c.id IN $ids RETURN c.id, "
                     "coalesce(c.health, 100), c.temp_traits ORDER BY c.id",
                     {"ids": cids})
    except Exception:
        try:
            rows = [(c, h, None) for c, h in _rows(
                conn, "MATCH (c:Character) WHERE c.id IN $ids RETURN c.id, "
                      "coalesce(c.health, 100) ORDER BY c.id", {"ids": cids})]
        except Exception as exc:
            print(f"[vampire-balance] prey read skipped: {exc}")
            return {}
    out = {}
    for cid, health, temps in rows:
        why = prey_block(health, temps, now_min)
        if why:
            out[cid] = why
    return out


def note_bite(conn, cid, result, now_min):
    """Compat no-op: rigid cooldown timers are replaced by natural caution."""
    return None
