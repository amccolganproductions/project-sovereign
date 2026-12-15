"""
religion_conflict.py — heresy, inquisition and verdicts (religion epic M12).

The seam was already there: secret_rite beats + the witness/rumor machinery
carry midnight devotions to open scandal. This module turns a scandal into
a PROCESS — accuser, denunciation, inquiry, trial, verdict — using the
drama engine's own thread machinery (caps, busy-checks and catch-up all
hold; the arc is indistinguishable from any other dark thread).

Verdict weights are modulated by rank: nobles recant their way out or pay —
they are never burned in v1 (excommunication is M13's answer for them).
"""
import datetime

from db import religion
from db import religion_catalog as catalog

_rows = religion._rows
_one = religion._one
h01 = religion.h01

# verdict weights (percent); noble accused: recant +20, execution 0
VERDICT_WEIGHTS = [("recant", 50), ("fine", 20), ("gaol", 15),
                   ("exile", 10), ("execution", 5)]
HERESY_FINE_FRAC = 0.30
HERESY_GAOL_DAYS = 7


def begin_heresy_process(conn, fort_id, ev):
    """Called from drama's scandal choke-point when a secret_rite goes to
    open scandal: find an accuser and will the heresy_trial arc into being.
    No accuser -> the rumor stays a rumor (texture, not process)."""
    from db import drama_engine as de

    accused = ev.get("subject_id")
    if not accused:
        return None
    flags = ev["detail_obj"].setdefault("flags", {})
    if flags.get("heresy_process"):
        return None

    state_faith = religion.fort_faith(conn, fort_id)
    roster = de._load_roster(conn, fort_id)
    by_cid = {m["cid"]: m for m in roster}
    if accused not in by_cid:
        return None

    accuser = None
    chaplain = next((m for m in roster if m.get("role_key") == "chaplain"
                     and m["cid"] != accused), None)
    if chaplain:
        accuser = chaplain
    else:
        zealots = sorted(
            (m for m in roster
             if "Zealous" in m["traits"] and m["cid"] != accused),
            key=lambda m: (-de._RANK_ORDER.get(m["rank"], 2), m["cid"]))
        accuser = zealots[0] if zealots else None
    if not accuser:
        return None

    today, _minutes = de.game_clock(conn)
    th_id = de.create_willed_thread(
        conn, fort_id, "heresy_trial",
        {"cid": accused, "name": by_cid[accused]["name"]},
        {"cid": accuser["cid"], "name": accuser["name"]},
        today or datetime.date(1066, 1, 1))
    if th_id:
        flags["heresy_process"] = th_id
        de._save_detail(conn, ev)
    return th_id


def heresy_verdict(conn, fort_id, th, end_min, pools):
    """The heresy_trial thread's verdict step (drama culmination). Where the
    county keeps a church court with a head to sit, the accusation process
    ends in a CHARGE: db/church_court mints the CaseNode and the Sunday
    sitting dooms it, calling apply_verdict as its executor. Elsewhere (no
    church court: a pagan county, the Cathars' own) the old verdict stands
    on the spot."""
    from db import drama_engine as de
    from db import church_court

    case_id = church_court.charge_heresy(conn, fort_id, th, end_min)
    if not case_id:
        return apply_verdict(conn, fort_id, th, end_min, pools)
    flags = th["detail_obj"].setdefault("flags", {})
    flags["outcome"] = "heresy_charged"
    flags["case_id"] = case_id
    de._save_detail(conn, th)
    de.bump_pin_epoch()
    return None


def apply_verdict(conn, fort_id, th, end_min, pools):
    """The court has heard enough. Keyed die over VERDICT_WEIGHTS; the
    outcome lands mechanically here and is remembered in flags.outcome.
    Since C6 this is the CHURCH COURT's executor (church_court._heresy_doom
    calls it on a found heresy); it is called directly only where no church
    court sits (heresy_verdict)."""
    from db import drama_engine as de

    accused = th["subject_id"]
    flags = th["detail_obj"].setdefault("flags", {})
    row = _one(conn, "MATCH (c:Character {id: $id}) RETURN "
                     "coalesce(c.is_noble, false), coalesce(c.gold, 0), "
                     "coalesce(c.is_dead, false)", {"id": accused})
    if not row or row[2]:
        flags["outcome"] = "moot"
        de._save_detail(conn, th)
        return
    noble, gold = bool(row[0]), int(row[1])

    # a hot church burns hotter: fervor >= 70 shifts weight from mercy
    state_faith = religion.fort_faith(conn, fort_id)
    fervor = religion._fervor_of(conn, catalog.resolve_id(state_faith or
                                                          "rel_catholic"))
    weights = []
    for name, w in VERDICT_WEIGHTS:
        if noble and name == "recant":
            w += 20
        if noble and name == "execution":
            name = "excommunicate"   # noble blood is cut off, not burned
        if fervor >= 70:
            if name == "recant":
                w = max(0, w - 10)
            elif name in ("gaol", "execution", "excommunicate"):
                w += 5
        weights.append((name, w))
    total = sum(w for _n, w in weights)
    pick = h01(f"{th['id']}|verdict") * total
    acc = 0
    verdict = "recant"
    for name, w in weights:
        acc += w
        if pick < acc:
            verdict = name
            break

    # P6 (faith ire): a trial EXPOSES the hidden faith - every soul who knows him now prices him
    # by it. Not on a recant (he abjures it before the court; the world prices him as before) nor
    # an execution (the dead are not re-priced). reprice_faith is idempotent, so the monthly
    # reveal or a later declaration of the same faith does not charge twice.
    if verdict in ("fine", "gaol", "exile", "excommunicate"):
        try:
            _hid = _one(conn, "MATCH (c:Character {id: $c})-[:SECRETLY_FOLLOWS]->"
                              "(r:ReligionNode) RETURN r.id ORDER BY r.id", {"c": accused})
            _pub = religion.religion_of(conn, accused)[0]
            if _hid and _pub:
                religion.reprice_faith(conn, accused, _pub, _hid[0])
        except Exception as exc:
            print(f"[religion] exposure re-price skipped: {exc}")

    if verdict == "recant":
        conn.execute("MATCH (c:Character {id: $c})-[r:SECRETLY_FOLLOWS]->"
                     "(:ReligionNode) DELETE r", {"c": accused})
        try:
            from db.religion_mechanics import RECANT_PIETY
            religion.grant_piety(conn, accused, RECANT_PIETY, "recant")
        except Exception:
            pass
        try:
            religion.recant_faith(conn, accused)   # an earlier exposure's price is reversed
        except Exception as exc:
            print(f"[religion] recant re-price skipped: {exc}")
    elif verdict == "fine":
        lord = None
        try:
            lord = de._fort_lord(conn, fort_id)
        except Exception:
            lord = None
        fine = max(1, int(gold * HERESY_FINE_FRAC))
        conn.execute("MATCH (c:Character {id: $c}) SET c.gold = c.gold - $g",
                     {"c": accused, "g": min(fine, gold)})
        if lord and lord.get("cid"):
            conn.execute("MATCH (c:Character {id: $c}) "
                         "SET c.gold = c.gold + $g",
                         {"c": lord["cid"], "g": min(fine, gold)})
    elif verdict == "gaol":
        de.apply_gaol(conn, fort_id, th, accused, end_min, pools,
                      days=HERESY_GAOL_DAYS)
    elif verdict == "exile":
        de.apply_exile(conn, fort_id, accused, end_min)
        conn.execute("MATCH (c:Character {id: $c})-[r:SECRETLY_FOLLOWS]->"
                     "(:ReligionNode) DELETE r", {"c": accused})
    elif verdict == "excommunicate":
        try:
            conn.execute("MATCH (c:Character {id: $c}) "
                         "SET c.excommunicated = true, "
                         "c.excommunicated_day = $d",
                         {"c": accused, "d": end_min // 1440})
        except Exception:
            pass  # column appears with religion_mechanics.ensure_schema
        conn.execute("MATCH (c:Character {id: $c})-[r:SECRETLY_FOLLOWS]->"
                     "(:ReligionNode) DELETE r", {"c": accused})
    elif verdict == "execution":
        try:
            from db.death_engine import kill
            r = kill(conn, accused, "heresy", at_minute=end_min)
            if r is None:   # parley-guarded or already dead: the cell instead
                de.apply_gaol(conn, fort_id, th, accused, end_min, pools,
                              days=HERESY_GAOL_DAYS)
                verdict = "gaol"
        except Exception:
            verdict = "gaol"

    # every verdict stokes the state church's fervor
    try:
        from db.religion_engine import bump_fervor
        if state_faith:
            bump_fervor(conn, state_faith, 5, "heresy_verdict")
    except Exception:
        pass

    flags["outcome"] = f"heresy_{verdict}"
    de._save_detail(conn, th)
    de.bump_pin_epoch()
