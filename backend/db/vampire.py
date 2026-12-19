"""vampire.py — the one module that says what a vampire IS (vampires epic).

`Vampire` was a hidden scandalous trait with no mechanics (traits.json). This
module owns the body of it; everything else asks here:

  * `is_vampire(hidden_traits)`   — THE reader. Never test the token by hand.
  * `make_vampire(conn, cid, now_min, *, fresh, turned_age=None)`
                                  — THE ONE TURNING DOOR. A bite's `turn`
    (crime_actions.bite) and the forge (a soul dealt Vampire) both come through
    it; nothing else writes the token.
  * `apparent_age(physique, true_age)` — the age the body SHOWS (it stopped
    the day it turned). The dossier's "Aged N" stays the true age.
  * `daily_pass(conn, now_min)`   — the berserk week's end (R3).

WHERE THE STATE LIVES. `turned_age`, `blood_mad_until` and `was_lunatic` ride
the `Character.physique` JSON (the way the twins' `twin_anchor` does). That
column is READ-MODIFY-WRITTEN here and every other key is kept exactly as it
was — other passes own those keys, and a whole-sheet write from a stale read
would erase them.

A SOUL WITH NO BODY SHEET YET gets no stub. `physique.ensure_physique` rolls
only a soul whose column is EMPTY, so writing `{"turned_age": N}` into an empty
column would leave that soul bodiless forever. The turned age is skipped
(said aloud) and the soul simply shows its true age until someone turns it
again after the roll. The forge must call make_vampire AFTER the body roll.

THE BERSERK WEEK (R3). A fresh vampire is `Lunatic` for seven days — stamped
into `visible_traits`, not the temp list, because mien, dress lapses and the
dialogue personality read only permanent traits. A soul that was Lunatic
before it turned stays Lunatic (`was_lunatic`); daily_pass removes only the
madness the turning gave. There is no temp-trait expiry hook (R2), which is why
this is a daily check and not an expiry.

Thirst lives in `db/needs.py` (builder B): `set_thirst` is called by name and a
missing function is a printed warning, never a failed turning.
"""
import json

VAMPIRE = "Vampire"
STRONG = "Strong"
LUNATIC = "Lunatic"
BLOOD_MAD_DAYS = 7

TURNED_AGE_KEY = "turned_age"
BLOOD_MAD_KEY = "blood_mad_until"
WAS_LUNATIC_KEY = "was_lunatic"
SIRE_CID_KEY = "sire_cid"
TRUE_SIRE_CID_KEY = "true_sire_cid"
TURNED_DAY_KEY = "turned_day"
DORMANT_KEY = "vampire_dormant"

AWAKEN_AGE = 14
MATURE_FREEZE_AGE = 19
INHERIT_ONE_PARENT_P = 0.50
INHERIT_TWO_PARENTS_P = 0.75

# Thirst seeded at the turning (plan contract): a fresh vampire wakes parched;
# a forge vampire has fed.
THIRST_FRESH = 20
THIRST_SETTLED = 100

TURNED_BY_KEY = "turned_by"

# THE SECRET A SOUL TURNED IN PLAY HOLDS (the forge's vampires are dealt their
# own by the enrichment). Written at the turning — the soul knows what it has
# become the moment it wakes — and used by the exposure path as its
# text_if_missing. First person, facts only: what it is and what that costs.
VAMPIRE_SECRET_TEXT = ("I am a vampire. I live on the blood of the living, "
                       "the sun sickens me, and my body has not aged a day "
                       "since I was made.")

# THE VAMPIRE'S OWN STATE, for the idle engine and the dialogue prompt
# (state_lines below). Second person, <= 2 short sentences.
STATE_SETTLED = ("You are a vampire: you live on blood, the sun sickens you "
                 "out of doors, and you stopped ageing at {turned_age}{years_ago}. "
                 "None in your household know what you are; a seen bite bares your secret.")
STATE_SETTLED_KNOWN = ("You are a vampire: you live on blood, the sun sickens you "
                       "out of doors, and you stopped ageing at {turned_age}{years_ago}. "
                       "{who} already {verb} what you are; keep the rest in the dark.")
STATE_SETTLED_MANY = ("You are a vampire: you live on blood, the sun sickens you "
                      "out of doors, and you stopped ageing at {turned_age}{years_ago}. "
                      "Word of what you are is already out; a seen bite brings the law.")
STATE_SETTLED_YEARS = ", {n} years ago"
STATE_FRESH = ("You were made a vampire {days}{by}; daylight sickens you "
               "outdoors, and in this first week the new hunger crowds "
               "out prudence. Your self-control is thin, and you are "
               "driven to feed recklessly rather than hold back.")
STATE_FRESH_BY = ", by {name}"
# Said when the thirst is quiet (the band word is silent then). The live run
# of 2026-09-29 had a new vampire at thirst 87 speak of "a roaring thirst":
# the fresh line promised a thirst larger than she was, and nothing said she
# had fed.
STATE_FED = "You have fed, and for now the thirst is quiet."


def _one(conn, q, p=None):
    res = conn.execute(q, p or {})
    return res.get_next() if res.has_next() else None


def _rows(conn, q, p=None):
    res = conn.execute(q, p or {})
    out = []
    while res.has_next():
        out.append(res.get_next())
    return out


def is_vampire(hidden_traits):
    """True when this hidden-trait sheet holds Vampire. Takes the list as
    stored (None, a list, or — tolerantly — a JSON string of one)."""
    if not hidden_traits:
        return False
    if isinstance(hidden_traits, str):
        try:
            parsed = json.loads(hidden_traits)
        except (ValueError, TypeError):
            return hidden_traits.strip() == VAMPIRE
        hidden_traits = parsed if isinstance(parsed, (list, tuple)) else []
    return VAMPIRE in [str(t) for t in hidden_traits]


def is_vampire_cid(conn, cid):
    """The graph door onto is_vampire. Fail-soft False."""
    if conn is None or not cid:
        return False
    try:
        row = _one(conn,
                   "MATCH (c:Character {id: $id}) RETURN c.hidden_traits "
                   "ORDER BY c.id LIMIT 1",
                   {"id": str(cid)})
        return bool(row and is_vampire(row[0]))
    except Exception:
        return False


def _sheet(raw):
    """The physique JSON as a dict, or None when there is no body sheet."""
    if isinstance(raw, dict):
        return raw
    if not raw:
        return None
    try:
        p = json.loads(raw)
    except (ValueError, TypeError):
        return None
    return p if isinstance(p, dict) else None


def is_dormant_vampire(phys_or_row):
    """True when this physique sheet (dict/JSON) or character dict holds a
    dormant inherited vampire bloodline not yet awakened."""
    if isinstance(phys_or_row, dict) and "physique" in phys_or_row:
        if is_vampire(phys_or_row.get("hidden_traits")):
            return False
        sheet = _sheet(phys_or_row.get("physique"))
    else:
        sheet = _sheet(phys_or_row)
    return bool(sheet and sheet.get(DORMANT_KEY))


def apparent_age(physique, true_age):
    """The age the body shows. `physique` is the sheet (dict or raw JSON).
    Vampires turned/awakened under MATURE_FREEZE_AGE (19) mature naturally
    with true_age up to 19 before freezing."""
    try:
        true_age = int(true_age)
    except (TypeError, ValueError):
        return true_age
    p = _sheet(physique)
    if not p:
        return true_age
    t = p.get(TURNED_AGE_KEY)
    if t is None:
        return true_age
    try:
        t_int = int(t)
        freeze_at = max(t_int, MATURE_FREEZE_AGE) if t_int < MATURE_FREEZE_AGE else t_int
        return min(true_age, freeze_at)
    except (TypeError, ValueError):
        return true_age


def _true_age(dob, now_min):
    if not dob:
        return None
    try:
        import datetime as _dt
        today = _dt.date.fromordinal(max(1, int(now_min) // 1440))
        return today.year - dob.year - (
            (today.month, today.day) < (dob.month, dob.day))
    except Exception:
        return None


def _strong_conflicts():
    """The physical traits that cannot stand beside Strong — read from
    traits.json's mutually exclusive groups (today: Frail)."""
    try:
        import os
        path = os.path.join(os.path.dirname(os.path.abspath(__file__)),
                            "traits.json")
        with open(path, encoding="utf-8") as fh:
            data = json.load(fh)
        out = set()
        for grp in (data.get("physical") or {}).get(
                "mutually_exclusive_groups") or []:
            if STRONG in grp:
                out.update(t for t in grp if t != STRONG)
        return out or {"Frail"}
    except Exception:
        return {"Frail"}


def _set_thirst(conn, cid, value, now_min):
    """needs.set_thirst by name (builder B). Missing = a warning, not a
    failure — the turning must not depend on the need having shipped."""
    try:
        from db import needs as _needs
        _needs.set_thirst(conn, cid, int(value), int(now_min))
        return True
    except (ImportError, AttributeError) as exc:
        print(f"[vampire] thirst not seeded for {cid} (needs.set_thirst "
              f"unavailable): {exc}")
    except Exception as exc:
        print(f"[vampire] thirst seed failed for {cid}: {exc}")
    return False


def secret_knowers(conn, cid):
    """Living souls (not `cid`) knowing `cid` is a vampire via KNOWS_DEED,
    secret_store.known_to, or KNOWS_FACT. Returns sorted [(cid, name)]."""
    if conn is None or not cid:
        return []
    found = {}
    try:
        from db import deeds as _deeds_sk
        _wc_sk = _deeds_sk.has_word_cols(conn)
        for k_id, k_nm, ref_id, facts, iv_txt, d_txt, via, belief in _rows(
            conn,
            "MATCH (k:Character)-[kd:KNOWS_DEED]->(d:Deed)<-[r:INVOLVED_IN]-"
            "(c:Character {id: $id}) WHERE d.kind = 'concealment' "
            "AND r.role = 'actor' AND k.id <> $id "
            "AND coalesce(k.is_dead, false) = false "
            "RETURN DISTINCT k.id, k.name, coalesce(d.ref_id, ''), "
            "coalesce(d.facts, ''), coalesce(r.text, ''), coalesce(d.text, ''), "
            "coalesce(kd.via, ''), "
            + ("coalesce(kd.belief, '') " if _wc_sk else "'' ")
            + "ORDER BY k.id", {"id": cid}):
            if (via or "") == "claimed" or (belief or "") == "disbelieved":
                continue
            if "vampire" in f"{ref_id} {facts} {iv_txt} {d_txt}".lower():
                found[k_id] = k_nm or ""
    except Exception:
        pass
    try:
        from db import secret_store as _ss
        extra = {kid for e in _ss.read(conn, cid)
                 if str(e.get("kind") or "").lower() == "vampire"
                 for kid in (e.get("known_to") or ()) if kid and kid != cid and kid not in found}
        if extra:
            for k_id, k_nm in _rows(
                conn, "MATCH (k:Character) WHERE k.id IN $ids "
                      "AND coalesce(k.is_dead, false) = false "
                      "RETURN k.id, k.name ORDER BY k.id", {"ids": sorted(extra)}):
                found[k_id] = k_nm or ""
    except Exception:
        pass
    try:
        for k_id, k_nm, claim in _rows(
            conn,
            "MATCH (k:Character)-[r:KNOWS_FACT]->(c:Character {id: $id}) "
            "WHERE k.id <> $id AND r.via <> 'claimed' "
            "AND r.key IN ['hidden_trait', 'secret'] "
            "AND coalesce(k.is_dead, false) = false "
            "RETURN k.id, k.name, coalesce(r.claim, '') ORDER BY k.id", {"id": cid}):
            if "vampire" in str(claim or "").lower() and k_id not in found:
                found[k_id] = k_nm or ""
    except Exception:
        pass
    if found:
        try:
            prow = _one(conn,
                        "MATCH (c:Character {id: $id}) RETURN c.physique "
                        "ORDER BY c.id LIMIT 1", {"id": cid})
            sheet = _sheet(prow[0]) if prow else None
            true_sire = str(sheet.get(TRUE_SIRE_CID_KEY) or "") if sheet else ""
            if (true_sire and true_sire in found
                    and str(sheet.get(SIRE_CID_KEY) or "") != true_sire):
                knows = False
                try:
                    from db import handshake as _hs_sk
                    knows = bool(_hs_sk.knows_vampire(conn, cid, true_sire))
                except Exception:
                    knows = False
                if not knows:
                    found.pop(true_sire, None)
        except Exception:
            pass
    return sorted(found.items())


def _lineage_clause(p, conn=None, cid=None, *, skip_sire=False):
    """<= 1 compact sentence naming known sire/childes (zero-oracle: never reads true_sire_cid)."""
    info = (sire_info(conn, cid) or {}) if (conn is not None and cid) else {}
    sire_nm = "" if skip_sire else (str(info.get("sire_name") or info.get("turned_by") or "") if (info.get("sire_cid") or info.get("turned_by")) else (str(p.get(TURNED_BY_KEY) or "") if (not info and (p.get(SIRE_CID_KEY) or p.get(TURNED_BY_KEY))) else ""))
    childes = [str(ch["name"]) for ch in (info.get("childes") or ()) if ch.get("name")]
    c_str = (", ".join(childes[:2]) + f" and {len(childes) - 2} other") if len(childes) > 2 else " and ".join(childes)
    if sire_nm and c_str: return f"{sire_nm} sired you, and you have sired {c_str} of your blood."
    if sire_nm: return f"{sire_nm} is your sire in the blood."
    return f"You sired {c_str}, who {'share' if len(childes) > 1 else 'shares'} your blood." if c_str else ""


def state_lines(physique, true_age, now_min, thirst=None, *, conn=None,
                cid=None, known_to=None):
    """Vampire self-state prompt lines (<= 2 short sentences + optional 1-sentence lineage), [] for mortals."""
    p = _sheet(physique)
    if not p or p.get(TURNED_AGE_KEY) is None and p.get(BLOOD_MAD_KEY) is None:
        return []
    fed = []
    try:
        from db import needs as _needs
        if thirst is not None and _needs.thirst_band(thirst) == "sated":
            fed = [STATE_FED]
    except Exception:
        pass
    until = p.get(BLOOD_MAD_KEY)
    if until is not None:
        try:
            left = int(until) - int(now_min)
        except (TypeError, ValueError):
            left = -1
        if left > 0:
            turned_day = (int(until) - BLOOD_MAD_DAYS * 1440) // 1440
            gone = max(0, int(now_min) // 1440 - turned_day)
            days = "today" if gone == 0 else "yesterday" if gone == 1 else f"{gone} days ago"
            by = p.get(TURNED_BY_KEY)
            fresh_fed = fed if (fed and thirst is not None and thirst >= 70) else []
            lin = _lineage_clause(p, conn, cid, skip_sire=bool(by))
            return ([STATE_FRESH.format(
                days=days, by=STATE_FRESH_BY.format(name=by) if by else "")] + fresh_fed + ([lin] if lin else []))[:2]
    t = p.get(TURNED_AGE_KEY)
    try:
        n = int(true_age) - int(t)
    except (TypeError, ValueError):
        n = 0
    yrs = STATE_SETTLED_YEARS.format(n=n) if n >= 2 else ""
    knowers = list(known_to) if known_to is not None else (
        secret_knowers(conn, cid) if (conn is not None and cid) else [])
    if knowers:
        names = [nm for _kid, nm in knowers if isinstance(nm, str) and nm] \
            if isinstance(knowers[0], (tuple, list)) else [str(x) for x in knowers if x]
        if 1 <= len(names) <= 3:
            who = ", ".join(names[:-1]) + f" and {names[-1]}" if len(names) > 1 else names[0]
            verb = "knows" if len(names) == 1 else "know"
            line = STATE_SETTLED_KNOWN.format(turned_age=t, years_ago=yrs, who=who, verb=verb)
        else:
            line = STATE_SETTLED_MANY.format(turned_age=t, years_ago=yrs)
    else:
        line = STATE_SETTLED.format(turned_age=t, years_ago=yrs)
    lin = _lineage_clause(p, conn, cid)
    return ([line] + fed + ([lin] if lin else []))[:2]


def sire_info(conn, cid):
    """Sire/Childe lineage for a vampire or dormant bloodline, or None for mortals."""
    if conn is None or not cid:
        return None
    row = _one(conn, "MATCH (c:Character {id: $id}) RETURN c.hidden_traits, c.physique", {"id": cid})
    if not row:
        return None
    sheet = _sheet(row[1]) or {}
    vamp, dormant = is_vampire(row[0]), bool(sheet.get(DORMANT_KEY))
    if not vamp and not dormant and not any(
        sheet.get(k) is not None for k in (SIRE_CID_KEY, TURNED_BY_KEY, TURNED_DAY_KEY, TURNED_AGE_KEY)):
        return None
    sire_cid, turned_by = sheet.get(SIRE_CID_KEY) or None, sheet.get(TURNED_BY_KEY) or None
    sire_name = turned_by
    if sire_cid:
        srow = _one(conn, "MATCH (c:Character {id: $id}) RETURN c.name", {"id": sire_cid})
        if srow and srow[0]:
            sire_name = srow[0]
    childes = []
    try:
        for ch_id, ch_name, ch_phys in _rows(
            conn, "MATCH (c:Character) WHERE c.physique CONTAINS $cid "
                  "RETURN c.id, c.name, c.physique ORDER BY c.id", {"cid": cid}):
            cs = _sheet(ch_phys) if ch_id != cid else None
            if cs and cs.get(SIRE_CID_KEY) == cid:
                childes.append({"cid": ch_id, "name": ch_name or "", "turned_day": cs.get(TURNED_DAY_KEY)})
    except Exception as exc:
        print(f"[vampire] childes lookup skipped for {cid}: {exc}")
    return {
        "sire_cid": sire_cid, "sire_name": sire_name, "turned_by": turned_by or sire_name,
        "turned_day": sheet.get(TURNED_DAY_KEY), "turned_age": sheet.get(TURNED_AGE_KEY),
        "childes": childes, "dormant": dormant and not vamp,
    }


def make_dormant_vampire(conn, cid):
    """Mark an inherited vampire child dormant until age 14: Strong + blood-red
    eyes + `vampire_dormant: True` in physique JSON, no Vampire trait/thirst."""
    row = _one(conn, "MATCH (c:Character {id: $id}) RETURN c.hidden_traits, "
                     "c.physical_traits, c.physique", {"id": cid})
    if not row:
        return {"ok": False, "reason": "no such soul"}
    if is_vampire(row[0]):
        return {"ok": True, "already": True, "dormant": False}
    physical = list(row[1] or [])
    new_phys = [t for t in physical if t not in _strong_conflicts()]
    if STRONG not in new_phys:
        new_phys.append(STRONG)
    if new_phys != physical:
        conn.execute("MATCH (c:Character {id: $id}) SET c.physical_traits = $p",
                     {"id": cid, "p": new_phys})
    sheet = _sheet(row[2])
    if sheet is None:
        return {"ok": False, "reason": "no body sheet"}
    sheet[DORMANT_KEY], sheet["eye_colour"] = True, "blood-red"
    conn.execute("MATCH (c:Character {id: $id}) SET c.physique = $p",
                 {"id": cid, "p": json.dumps(sheet)})
    return {"ok": True, "already": False, "dormant": True}


def _notify_awakening(conn, cid, now_min):
    """Urgent zero-oracle household word when a player's child or household youth awakens blood-mad at 14."""
    try:
        from db import location_chain, word
        pid = word.player_id(conn)
        if not pid or str(cid) == str(pid): return None
        is_child = bool(_one(conn, "MATCH (p:Character {id: $p})-[:IS_PARENT_OF]->(c:Character {id: $c}) RETURN c.id ORDER BY c.id LIMIT 1", {"p": str(pid), "c": str(cid)}))
        seat = str(word.seat_of(conn, pid) or "")
        lr = _one(conn, "MATCH (c:Character {id: $c}) OPTIONAL MATCH (c)-[:LOCATED_IN]->(l:LocationNode) RETURN coalesce(c.home_id, ''), coalesce(l.id, '') ORDER BY l.id LIMIT 1", {"c": str(cid)})
        fort = next((f for p in ((lr[1], lr[0]) if lr else ()) if p and (f := location_chain.fort_of_location(conn, str(p)))), "")
        if not (is_child or (seat and fort == seat)): return None
        return word.send_word(conn, facts=[f"{word.tok(cid)} has fallen into a sudden, terrifying madness and pale fever at fourteen and must be watched at once."],
                              subjects=[str(cid)], origin_id=fort or seat or (str(lr[1] or lr[0]) if lr else ""),
                              scope=word.HOUSEHOLD if (seat and fort == seat) else word.FAR, kind="illness", at_minute=int(now_min), urgent=True)
    except Exception: return None


def awaken_dormant_due(conn, now_min):
    """Awaken every living dormant-vampire child who has reached AWAKEN_AGE (14)."""
    awakened = []
    try:
        rows = _rows(conn, "MATCH (c:Character) WHERE c.physique CONTAINS 'vampire_dormant' "
                           "AND coalesce(c.is_dead, false) = false "
                           "RETURN c.id, c.dob, c.physique, c.hidden_traits ORDER BY c.id")
    except Exception as exc:
        print(f"[vampire] dormant awaken scan skipped: {exc}")
        return awakened
    for cid, dob, raw_phys, hidden in rows:
        sheet = _sheet(raw_phys)
        if not sheet or not sheet.get(DORMANT_KEY):
            continue
        if is_vampire(hidden):
            sheet.pop(DORMANT_KEY, None)
            try:
                conn.execute("MATCH (c:Character {id: $id}) SET c.physique = $p",
                             {"id": cid, "p": json.dumps(sheet)})
            except Exception:
                pass
            continue
        age = _true_age(dob, now_min)
        if age is not None and age >= AWAKEN_AGE:
            if make_vampire(conn, cid, int(now_min), fresh=True, inherited=True).get("ok"):
                awakened.append(cid)
                _notify_awakening(conn, cid, now_min)
    return awakened


def make_vampire(conn, cid, now_min, *, fresh, turned_age=None, turned_by=None,
                 sire_cid=None, true_sire_cid=None, inherited=False):
    """THE ONE TURNING DOOR. Idempotent on the token and the Strong trait;
    `turned_age` is written once (a re-turning never makes a body younger).

    Returns a dict saying what was done:
      {"ok", "already", "turned_age", "blood_mad_until", "was_lunatic",
       "thirst_seeded"}
    """
    row = _one(conn,
               "MATCH (c:Character {id: $id}) RETURN c.hidden_traits, "
               "c.physical_traits, c.visible_traits, c.physique, c.dob",
               {"id": cid})
    if not row:
        return {"ok": False, "reason": "no such soul"}
    hidden, physical, visible, raw_phys, dob = row
    hidden = list(hidden or [])
    physical = list(physical or [])
    visible = list(visible or [])
    already = VAMPIRE in hidden

    # the token
    if not already:
        hidden.append(VAMPIRE)
        conn.execute("MATCH (c:Character {id: $id}) SET c.hidden_traits = $h",
                     {"id": cid, "h": hidden})

    # the body: Strong, and nothing that says otherwise
    conflicts = _strong_conflicts()
    new_phys = [t for t in physical if t not in conflicts]
    if STRONG not in new_phys:
        new_phys.append(STRONG)
    if new_phys != physical:
        conn.execute("MATCH (c:Character {id: $id}) "
                     "SET c.physical_traits = $p", {"id": cid, "p": new_phys})

    # the physique JSON: read-modify-write, every other key kept
    out = {"ok": True, "already": already, "turned_age": None,
           "blood_mad_until": None, "was_lunatic": None,
           "thirst_seeded": False, "inherited": bool(inherited)}
    sheet = _sheet(raw_phys)
    if sheet is None:
        print(f"[vampire] {cid} has no body sheet yet: turned_age skipped "
              f"(the forge must turn AFTER the physique roll)")
    else:
        changed = False
        if sheet.pop(DORMANT_KEY, None) is not None:
            changed = True
        if sheet.get(TURNED_AGE_KEY) is None:
            age = turned_age if turned_age is not None \
                else _true_age(dob, now_min)
            if age is not None:
                sheet[TURNED_AGE_KEY] = int(age)
                changed = True
        out["turned_age"] = sheet.get(TURNED_AGE_KEY)
        _true_sire = true_sire_cid if true_sire_cid is not None else sire_cid
        if fresh:
            was = LUNATIC in visible
            if sheet.get(BLOOD_MAD_KEY) is not None:
                was = bool(sheet.get(WAS_LUNATIC_KEY))
            sheet[BLOOD_MAD_KEY] = int(now_min) + BLOOD_MAD_DAYS * 1440
            sheet[WAS_LUNATIC_KEY] = bool(was)
            sheet["eye_colour"] = "blood-red"
            if sheet.get(TURNED_DAY_KEY) is None:
                sheet[TURNED_DAY_KEY] = int(now_min) // 1440
            if turned_by:
                sheet[TURNED_BY_KEY] = str(turned_by)
            if sire_cid:
                sheet[SIRE_CID_KEY] = str(sire_cid)
            if _true_sire:
                sheet[TRUE_SIRE_CID_KEY] = str(_true_sire)
            out["blood_mad_until"] = sheet[BLOOD_MAD_KEY]
            out["was_lunatic"] = bool(was)
            changed = True
        else:
            if sire_cid and not sheet.get(SIRE_CID_KEY):
                sheet[SIRE_CID_KEY] = str(sire_cid)
                changed = True
            if _true_sire and not sheet.get(TRUE_SIRE_CID_KEY):
                sheet[TRUE_SIRE_CID_KEY] = str(_true_sire)
                changed = True
        if changed:
            conn.execute("MATCH (c:Character {id: $id}) SET c.physique = $p",
                         {"id": cid, "p": json.dumps(sheet)})

    # the berserk week (R3): Lunatic among the PERMANENT traits
    if fresh and LUNATIC not in visible:
        visible.append(LUNATIC)
        conn.execute("MATCH (c:Character {id: $id}) "
                     "SET c.visible_traits = $v", {"id": cid, "v": visible})

    # A soul turned in play knows what it is: its secret is written now (the
    # forge's vampires were dealt theirs by the enrichment; kept if present).
    if fresh:
        try:
            from db import secret_store as _ss
            entries = _ss.read(conn, cid)
            if _ss.truth_of(entries, VAMPIRE) is None:
                _ss.write(conn, cid, _ss.add(entries, VAMPIRE_SECRET_TEXT,
                                             kind=VAMPIRE))
        except Exception as exc:
            print(f"[vampire] secret not written for {cid}: {exc}")

    out["thirst_seeded"] = _set_thirst(
        conn, cid, THIRST_FRESH if fresh else THIRST_SETTLED, now_min)
    print(f"[vampire] {cid} turned (fresh={bool(fresh)}, "
          f"already={already}, turned_age={out['turned_age']}, "
          f"inherited={bool(inherited)})")
    return out


def daily_pass(conn, now_min):
    """R3's clean-up: end expired berserk weeks (preserving sire_cid/turned_by/
    turned_day lineage forever!) and awaken dormant children at age 14."""
    awaken_dormant_due(conn, now_min)
    calmed = 0
    try:
        rows = _rows(conn,
                     "MATCH (c:Character) WHERE 'Vampire' IN c.hidden_traits "
                     "RETURN c.id, c.physique, c.visible_traits ORDER BY c.id")
    except Exception as exc:
        print(f"[vampire] daily pass skipped: {exc}")
        return 0
    for cid, raw_phys, visible in rows:
        sheet = _sheet(raw_phys)
        if not sheet or sheet.get(BLOOD_MAD_KEY) is None:
            continue
        try:
            until = int(sheet.get(BLOOD_MAD_KEY))
        except (TypeError, ValueError):
            until = 0
        if until > int(now_min):
            continue
        try:
            from db import needs as _needs_dp
            _needs_dp._bank_thirst(conn, cid, int(now_min))
        except Exception as exc:
            print(f"[vampire] thirst bank skipped for {cid}: {exc}")
        was = bool(sheet.get(WAS_LUNATIC_KEY))
        sheet.pop(BLOOD_MAD_KEY, None)
        sheet.pop(WAS_LUNATIC_KEY, None)
        try:
            conn.execute("MATCH (c:Character {id: $id}) SET c.physique = $p",
                         {"id": cid, "p": json.dumps(sheet)})
            if not was:
                vis = [t for t in (visible or []) if t != LUNATIC]
                if vis != list(visible or []):
                    conn.execute("MATCH (c:Character {id: $id}) "
                                 "SET c.visible_traits = $v",
                                 {"id": cid, "v": vis})
            calmed += 1
        except Exception as exc:
            print(f"[vampire] berserk week end skipped for {cid}: {exc}")
    return calmed


# ---------------------------------------------------------------------------
# Bite failure cooldown retired: failed bites now escalate naturally into
# combat/witness consequences rather than an arbitrary 24h lock. Helpers kept
# as safe no-ops so callers never break.
# ---------------------------------------------------------------------------
BITE_FAIL_KEY = "bite_fail_until"
BITE_FAIL_COOLDOWN_MIN = 0


def bite_barred_until(conn, cid, now_min):
    """Retired 24h bite cooldown; always returns None."""
    return None


def bite_barred_hours(conn, cid, now_min):
    """Retired 24h bite cooldown; always returns 0."""
    return 0


def stamp_bite_failure(conn, cid, now_min):
    """Retired 24h bite cooldown; safe no-op returning None."""
    return None


record_bite_failure = stamp_bite_failure
