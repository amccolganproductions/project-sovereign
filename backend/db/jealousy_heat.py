"""jealousy_heat.py - JEALOUSY J2: the HEAT of a soul about a beloved turning elsewhere, and its outcomes.

Plan: ~/.claude/plans/jealousy.md (the "User round" and "Argon plan review folded" sections bind).

THE LAW OF THIS MODULE
  * heat(soul, beloved) is READ, never stored (like marriage_strain.strain). It is built only from
    what the SOUL holds: a romantic act she SAW (eyeshot's sight memories, her own HAS_MEMORY), a deed she
    KNOWS (a KNOWS_DEED row: seen, told or learned), and the open bonds of her own household (a co-wife or
    a concubine taken after her is no secret). It never reads the romance arc table, the schedule or the
    attraction edges: an affair she has not seen or heard of adds nothing.
  * It is scaled by the soul's DISPOSITION D (jealousy_of, 0..100, 50 = steady) on a curve, not a line:
    multiplier 2 ** ((D - 50) / 15) -> D20 x0.25, D50 x1, D80 x4, D95 x8.
  * Decay: a ~30-day half-life by the evidence's date. Standing evidence (a co-wife, a concubine in the
    house) decays to a floor, not to nothing: she is still there. Reassurance (the beloved's warm acts
    toward the soul that are on record: a deed both are in - a kiss, a night, a gift) counts against it.
  * Outcomes ride existing doors (plot_keep motive, marriage_strain grievance, IS_RIVAL, the idle snapshot's
    grudge for a confrontation, the consent rules answer, the soul's own prompt line); this file only
    decides WHAT HEAT IS and hands the numbers over. Nothing here speaks for a soul.

THE SHIM. jealousy J1 builds db/jealousy.py with jealousy_of(conn, cid) -> int and scar(conn, cid, amount,
why). On a base that lacks it, this module's lazy import falls back to 50 / a no-op, so the code works
before and after the merge.

POST-COMMIT ONLY for sync_rivals / on_* (they write); heat() and the readers are read-only.
"""
import datetime

# ---- the numbers (plan section "Heat" and the user's worked examples) -------------------------------------
HALF_LIFE_DAYS = 30.0
STANDING_FLOOR = 0.30                 # a co-wife / concubine in the house never fully fades
HORIZON_DAYS = 365                    # evidence older than a year is not read at all
CURVE_SPAN = 15.0                     # multiplier 2 ** ((D - 50) / 15)
HEAT_CAP = 100

W_FLIRT = 15                          # a flirt seen (kiss, embrace)
W_COURTSHIP_HEARD = 20
W_CO_WIFE = 20                        # a concubine / co-wife taken after the soul
W_AFFAIR = 40                         # an affair learned or seen
W_LAUNDRY_INTIMACY = 22               # circumstantial intimacy stain washed on a beloved's clothes
W_HAND = 5                            # a touched hand
W_TOURNEY_FAVOUR = 20                 # public tournament favour tied to another's sleeve
W_HUNT_TRYST = 25                     # spotted slipping away into the covert on a hunt

# a romantic sight memory's weight by the eyeshot kind (the id of the memory carries the kind)
SIGHT_WEIGHT = {"hold_hands": W_HAND, "stroke": 8, "caress": 10, "kiss": W_FLIRT, "embrace": W_FLIRT,
                "tourney_favour": W_TOURNEY_FAVOUR,
                "lie_beside": 20, "be_intimate": W_AFFAIR, "lie_together": W_AFFAIR}
# a deed the soul KNOWS, the beloved a doer, the soul not in it: evidence
DEED_WEIGHT = {"intimacy": W_AFFAIR, "one_night": W_AFFAIR, "lovers_begun": 30, "tenderness": W_FLIRT,
               "courtship": W_COURTSHIP_HEARD, "favour": W_TOURNEY_FAVOUR, "concealment": W_HUNT_TRYST}
_JEAL_CONCEAL_FACTS = ("hunt_slip_away", "clandestine_rendezvous")
_DEED_FACT_CUT = (
    " AND (d.kind <> 'concealment' OR coalesce(d.facts, '') CONTAINS 'hunt_slip_away'"
    " OR coalesce(d.facts, '') CONTAINS 'clandestine_rendezvous')"
    " AND (d.kind <> 'favour' OR coalesce(d.facts, '') CONTAINS 'tournament_favour')"
)
# a deed the soul AND the beloved are both in: reassurance (counts against the heat)
REASSURE_WEIGHT = {"intimacy": 12, "tenderness": 8, "one_night": 8, "lovers_begun": 10, "gift": 8,
                   "wedding": 15}

# the scars (jealousy.scar amounts, BEFORE the soul's own forgiving / vengeful shaping, which is J1's door)
SCAR_BOND = 2                         # a concubine / co-wife taken after the soul
SCAR_BOND_EASY = 1                    # ... for an easy-going soul
SCAR_AFFAIR = 10                      # a known affair
SCAR_PLOT = 10                        # a betrayal plot by the partner
EASY_TRAITS = ("Content", "Trusting", "Humble")
EASY_D = 35

# thresholds
CONFRONT_HEAT = 35                    # an enriched soul may have it out
RIVAL_HEAT = 60                       # IS_RIVAL toward the rival
GRIEVANCE_HEAT = 60                   # marriage_strain's co-wife / concubine grievance
REFUSE_HEAT = 35                      # the bed's rules answer starts to weigh it
PLOT_D = 70                           # plot_keep: the disposition ...
PLOT_HEAT = 80                        # ... and the heat the 'jealousy' motive needs
CURDLED_OPINION = -35                 # love curdled: the partner is a target

# the band ids of a heat (the WORDS are the orchestrator's; see BAND_WORDS)
BANDS = ((0, "none"), (CONFRONT_HEAT, "stirred"), (RIVAL_HEAT, "burning"), (PLOT_HEAT, "consumed"))

# The soul's own "how jealous of whom" line (Opus's text, jealousy J2), volatile side of the dialogue
# prompt. The WORDING lives in dialogue_dynamic_ext (DYN_JEALOUS_LINE with {band_word}, {beloved},
# {rival}; the rival CLAUSE is DYN_JEALOUS_RIVAL_KNOWN built from the name the SOUL knows, or
# DYN_JEALOUS_RIVAL_UNKNOWN when she knows no name). No example lines.
# One word per band id (DATA - the editor does not list this dict).
BAND_WORDS = {"stirred": "uneasy", "burning": "burning", "consumed": "consumed"}

# probes: a disposition override by cid, and the scar calls made (bounded)
D_OVERRIDE = {}
SCAR_LOG = []
_SCAR_LOG_MAX = 200


# ---------------------------------------------------------------------------
# small plumbing
# ---------------------------------------------------------------------------

def _rows(conn, q, p=None):
    res = conn.execute(q, p or {})
    out = []
    while res.has_next():
        out.append(res.get_next())
    return out


def _one(conn, q, p=None):
    r = _rows(conn, q, p)
    return r[0] if r else None


def _today_ord(conn):
    from db import drama_engine as de
    d, _m = de.game_clock(conn)
    return d.toordinal() if d else 0


def _ord_of_minute(minute):
    return max(1, int(minute or 0) // 1440)


def _ord_of(d):
    if d is None:
        return None
    if isinstance(d, datetime.datetime):
        return d.date().toordinal()
    if isinstance(d, datetime.date):
        return d.toordinal()
    try:
        return int(d)
    except (TypeError, ValueError):
        return None


def _decay(age_days, standing=False):
    f = 0.5 ** (max(0.0, float(age_days)) / HALF_LIFE_DAYS)
    return max(STANDING_FLOOR, f) if standing else f


# ---------------------------------------------------------------------------
# the shim to jealousy J1
# ---------------------------------------------------------------------------

def jealousy_of(conn, cid):
    """The soul's disposition 0..100 (50 = steady). J1's door when it exists; else the column when the world
    has one; else 50. A probe may pin it in D_OVERRIDE."""
    if cid in D_OVERRIDE:
        return int(D_OVERRIDE[cid])
    try:
        from db import jealousy as _j
        return int(_j.jealousy_of(conn, cid))
    except ImportError:
        pass
    except Exception as exc:
        print(f"[jealousy] jealousy_of skipped: {exc}")
        return 50
    try:
        row = _one(conn, "MATCH (c:Character {id: $c}) RETURN c.jealousy", {"c": cid})
        if row and row[0] is not None and int(row[0]) >= 0:
            return int(row[0])
    except Exception:
        pass
    return 50


def scar(conn, cid, amount, why):
    """J1's scar door (the disposition moves, and stays moved), or a no-op on a base without it. Every call is
    noted in SCAR_LOG for the probe. Never raises."""
    if not cid or not amount:
        return False
    SCAR_LOG.append((cid, int(amount), str(why)))
    del SCAR_LOG[:-_SCAR_LOG_MAX]
    try:
        from db import jealousy as _j
        _j.scar(conn, cid, int(amount), why)
        return True
    except ImportError:
        return False
    except Exception as exc:
        print(f"[jealousy] scar skipped: {exc}")
        return False


def multiplier(d):
    return 2.0 ** ((float(d) - 50.0) / CURVE_SPAN)


def band_of(h):
    out = "none"
    for floor, name in BANDS:
        if h >= floor:
            out = name
    return out


# ---------------------------------------------------------------------------
# who is beloved
# ---------------------------------------------------------------------------

def beloveds(conn, soul):
    """[(cid, kind)] the soul holds dear in the bonds that are hers: a spouse, a lover, her patron (she is a
    concubine), her concubine (she is the patron). Living only. Sorted, deduped."""
    out = {}
    q = ("MATCH (c:Character {id: $c})-[:%s]-(o:Character) WHERE coalesce(o.is_dead, false) = false "
         "RETURN DISTINCT o.id ORDER BY o.id")
    for rel, kind in (("MARRIED_TO", "spouse"), ("IS_LOVER", "lover")):
        try:
            for (oid,) in _rows(conn, q % rel, {"c": soul}):
                out.setdefault(oid, kind)
        except Exception:
            pass
    try:
        for (oid,) in _rows(conn, "MATCH (c:Character {id: $c})-[:CONCUBINE_OF]->(o:Character) "
                                  "WHERE coalesce(o.is_dead, false) = false RETURN DISTINCT o.id ORDER BY o.id",
                            {"c": soul}):
            out.setdefault(oid, "patron")
        for (oid,) in _rows(conn, "MATCH (o:Character)-[:CONCUBINE_OF]->(c:Character {id: $c}) "
                                  "WHERE coalesce(o.is_dead, false) = false RETURN DISTINCT o.id ORDER BY o.id",
                            {"c": soul}):
            out.setdefault(oid, "concubine")
    except Exception:
        pass       # CONCUBINE_OF is a lazy table
    out.pop(soul, None)
    return sorted(out.items())


# ---------------------------------------------------------------------------
# the evidence
# ---------------------------------------------------------------------------

_SIGHT_PREFIX = "mem_ev_sight_"
_LAUNDRY_JEAL_PREFIX = "mem_laundry_jeal_"


def _laundry_evidence(conn, soul, beloved, today):
    """Intimacy-stained garments of `beloved` washed by `soul` on a day they did not couple."""
    out = []
    for _mid, dt in _rows(conn, "MATCH (s:Character {id: $s})-[:HAS_MEMORY]->(m:MemoryNode)-[:ABOUT_CHARACTER]->"
                                "(b:Character {id: $b}) WHERE m.id STARTS WITH $p "
                                "RETURN m.id, m.current_date ORDER BY m.current_date DESC, m.id LIMIT 12",
                          {"s": soul, "b": beloved, "p": _LAUNDRY_JEAL_PREFIX}):
        day = _ord_of(dt)
        if day is not None and (today - day) <= HORIZON_DAYS:
            out.append({"source": "laundry", "kind": "intimacy_stain", "rival": "",
                        "weight": W_LAUNDRY_INTIMACY, "day": day, "age": today - day, "standing": False})
    return out


def _sight_kind(mem_id):
    rest = mem_id[len(_SIGHT_PREFIX):]
    for k in sorted(SIGHT_WEIGHT, key=len, reverse=True):
        if rest.startswith(k + "_"):
            return k
    return ""


def _sight_evidence(conn, soul, beloved, today):
    """Romantic sights the SOUL witnessed of the beloved with another: her own sight memories (eyeshot)."""
    rows = _rows(conn, "MATCH (s:Character {id: $s})-[:HAS_MEMORY]->(m:MemoryNode)-[:ABOUT_CHARACTER]->"
                       "(b:Character {id: $b}) WHERE m.id STARTS WITH $p "
                       "RETURN m.id, m.current_date ORDER BY m.current_date DESC, m.id LIMIT 40",
                 {"s": soul, "b": beloved, "p": _SIGHT_PREFIX})
    if not rows:
        return []
    ids = [r[0] for r in rows]
    others = {}
    for mid, oid in _rows(conn, "MATCH (m:MemoryNode)-[:ABOUT_CHARACTER]->(o:Character) WHERE m.id IN $i "
                                "AND o.id <> $b RETURN m.id, o.id ORDER BY m.id, o.id",
                          {"i": ids, "b": beloved}):
        others.setdefault(mid, oid)
    out = []
    for mid, dt in rows:
        kind = _sight_kind(mid)
        w = SIGHT_WEIGHT.get(kind)
        day = _ord_of(dt)
        if not w or day is None:
            continue
        rival = others.get(mid, "")
        if rival == soul:
            continue
        age = today - day
        if age > HORIZON_DAYS:
            continue
        out.append({"source": "sight", "kind": kind, "rival": rival, "weight": w, "day": day, "age": age,
                    "standing": False})
    return out


# a reassurance needs the soul and the beloved to be the COUPLE of the deed (never a guest, never the beloved's
# wedding to someone else): these roles; a gift runs from the beloved (actor) to the soul (beneficiary).
_COUPLE_ROLES = ("actor", "partner", "bride", "groom")


def _deed_evidence(conn, soul, beloved, today):
    """(evidence, reassurance): deeds the soul KNOWS the beloved is in. Soul not in the cast -> evidence
    (rival = the other doer); soul in the cast AS THE COUPLE -> reassurance. Rumour is not knowledge
    (ALLEGED_IN is not INVOLVED_IN), a deed she disbelieves counts for nothing, and a deed she saw or was told
    of with the doer UNKNOWN ('saw_unknown' / 'told_unknown') names no one to her: it is not read at all (the
    beloved is not identified to her, and a rival must never be attributed). Disbelieved rows and irrelevant
    kinds are cut in Cypher BEFORE the LIMIT, and an affair's parent is dropped once an occurrence is read."""
    from db import deeds
    cut = " AND coalesce(k.via, '') <> 'saw_unknown' AND coalesce(k.via, '') <> 'told_unknown'"
    if deeds.has_word_cols(conn):
        cut += " AND coalesce(k.belief, '') <> 'disbelieved'"
    rows = _rows(conn, "MATCH (b:Character {id: $b})-[i:INVOLVED_IN]->(d:Deed)<-[k:KNOWS_DEED]-"
                       "(s:Character {id: $s}) WHERE d.kind IN $k AND i.role IN $roles "
                       f"AND coalesce(d.rumour, false) = false{cut}{_DEED_FACT_CUT} "
                       "RETURN d.id, d.kind, d.minute, coalesce(d.part_of, ''), coalesce(d.facts, '') "
                       "ORDER BY d.minute DESC, d.id LIMIT 40",
                 {"s": soul, "b": beloved, "k": sorted(DEED_WEIGHT),
                  "roles": ["actor", "partner", "other", "beneficiary", "receiver"]})
    # the deeds the soul is IN with the beloved (reassurance): the soul must be in the cast, so a gift or a
    # wedding between others never fills the window
    rrows = _rows(conn, "MATCH (b:Character {id: $b})-[i:INVOLVED_IN]->(d:Deed)<-[j:INVOLVED_IN]-"
                        "(s:Character {id: $s}), (s)-[k:KNOWS_DEED]->(d) WHERE d.kind IN $k "
                        f"AND coalesce(d.rumour, false) = false{cut} "
                        "RETURN d.id, d.kind, d.minute, coalesce(d.part_of, ''), i.role, j.role "
                        "ORDER BY d.minute DESC, d.id LIMIT 40",
                  {"s": soul, "b": beloved, "k": sorted(REASSURE_WEIGHT)})
    if not rows and not rrows:
        return [], []
    parents = {r[3] for r in rows if r[3]}
    rows = [r for r in rows if r[0] not in parents]
    cast = deeds.involved_bulk(conn, [r[0] for r in rows]) if rows else {}
    ev, re_ = [], []
    for did, kind, minute, _po, raw_facts in rows:
        day = _ord_of_minute(minute)
        age = today - day
        if age > HORIZON_DAYS:
            continue
        facts = {f.strip() for f in str(raw_facts or "").split(",") if f.strip()}
        if kind == "concealment" and not (facts & set(_JEAL_CONCEAL_FACTS)):
            continue
        if kind == "favour" and "tournament_favour" not in facts:
            continue
        members = cast.get(did) or []
        if any(c == soul for c, _r in members):
            continue                       # the soul is in it: not evidence about the beloved
        w = DEED_WEIGHT.get(kind)
        if not w:
            continue
        rivals = [c for c, r in members if c != beloved and r in ("actor", "partner", "other", "receiver", "beneficiary")]
        ev.append({"source": "deed", "kind": kind, "rival": rivals[0] if rivals else "", "weight": w,
                   "day": day, "age": age, "standing": False})
    rparents = {r[3] for r in rrows if r[3]}
    for did, kind, minute, _po, brole, srole in rrows:
        if did in rparents:
            continue
        day = _ord_of_minute(minute)
        age = today - day
        w = REASSURE_WEIGHT.get(kind)
        if age > HORIZON_DAYS or not w:
            continue
        if kind == "gift":
            couple = brole == "actor" and srole == "beneficiary"
        else:
            couple = brole in _COUPLE_ROLES and srole in _COUPLE_ROLES
        if couple:
            re_.append({"source": "deed", "kind": kind, "rival": "", "weight": w, "day": day, "age": age,
                        "standing": False})
    return ev, re_


def _bond_day(conn, a, b):
    """The ordinal day the bond between a and b (a spouse of b, or a concubine of b) began, or None."""
    try:
        row = _one(conn, "MATCH (a:Character {id: $a})-[m:MARRIED_TO]->(b:Character {id: $b}) "
                         "RETURN m.wed ORDER BY m.wed LIMIT 1", {"a": a, "b": b})
    except Exception:
        row = _one(conn, "MATCH (a:Character {id: $a})-[m:MARRIED_TO]->(b:Character {id: $b}) "
                         "RETURN 1 AS x ORDER BY x LIMIT 1", {"a": a, "b": b})
        row = (None,) if row else None
    if row:
        d = _ord_of(row[0])
        if d is None:
            # an older bond with no date of its own: the soul's latest wedding day (lazy column - guarded)
            try:
                lw = _one(conn, "MATCH (c:Character {id: $c}) RETURN c.last_wed_day", {"c": a})
            except Exception:
                lw = None
            d = _ord_of(lw[0]) if lw and lw[0] else None
        return d
    try:
        row = _one(conn, "MATCH (a:Character {id: $a})-[c:CONCUBINE_OF]->(b:Character {id: $b}) "
                         "RETURN c.since ORDER BY c.since LIMIT 1", {"a": a, "b": b})
    except Exception:
        row = None
    return _ord_of(row[0]) if row else None


def _standing_evidence(conn, soul, beloved, today):
    """A co-wife or a concubine the beloved took AFTER the soul's own bond with them. The household's open
    bonds are no secret to the one who lives in it. (kind 'co_wife' | 'concubine_taken')"""
    spouses = [r[0] for r in _rows(
        conn, "MATCH (b:Character {id: $b})-[:MARRIED_TO]->(o:Character) WHERE o.id <> $s "
              "AND coalesce(o.is_dead, false) = false RETURN o.id ORDER BY o.id",
        {"b": beloved, "s": soul})]
    concs = []
    try:
        concs = [r[0] for r in _rows(
            conn, "MATCH (o:Character)-[:CONCUBINE_OF]->(b:Character {id: $b}) WHERE o.id <> $s "
                  "AND coalesce(o.is_dead, false) = false RETURN o.id ORDER BY o.id",
            {"b": beloved, "s": soul})]
    except Exception:
        pass
    if not spouses and not concs:
        return []
    mine = _bond_day(conn, soul, beloved)
    if mine is None:
        mine = _bond_day(conn, beloved, soul)         # she is the patron: her own concubine's day
    if mine is None:
        return []
    cand = [(oid, "co_wife", _bond_day(conn, oid, beloved)) for oid in spouses]
    cand += [(oid, "concubine_taken", _bond_day(conn, oid, beloved)) for oid in concs]
    out, seen = [], set()
    for oid, kind, day in cand:
        if oid in seen or day is None or day <= mine:
            continue
        seen.add(oid)
        age = today - day
        if age > 3 * HORIZON_DAYS:
            continue
        out.append({"source": "bond", "kind": kind, "rival": oid, "weight": W_CO_WIFE, "day": day, "age": age,
                    "standing": True})
    return out


def heat(conn, soul, beloved, *, today=None):
    """The heat of `soul` about `beloved` turning elsewhere. READ, never stored.
    -> {"heat": 0..100, "raw": float, "disposition": D, "rivals": {cid: share 0..1}, "evidence": [...],
        "reassurance": [...], "beloved": beloved}.
    evidence: [{"source": sight|deed|bond, "kind", "rival", "weight", "day", "age", "standing", "value"}]
    (value = weight after decay). Bounded: a handful of indexed queries, no world scan."""
    out = {"heat": 0, "raw": 0.0, "disposition": 50, "rivals": {}, "evidence": [], "reassurance": [],
           "beloved": beloved}
    if not soul or not beloved or soul == beloved:
        return out
    d = jealousy_of(conn, soul)
    out["disposition"] = d
    if today is None:
        today = _today_ord(conn)
    ev = []
    re_ = []
    for fn in (_sight_evidence, _laundry_evidence):
        try:
            ev += fn(conn, soul, beloved, today)
        except Exception as exc:
            print(f"[jealousy] {fn.__name__} skipped: {exc}")
    try:
        e2, r2 = _deed_evidence(conn, soul, beloved, today)
        ev += e2
        re_ += r2
    except Exception as exc:
        print(f"[jealousy] deed evidence skipped: {exc}")
    try:
        ev += _standing_evidence(conn, soul, beloved, today)
    except Exception as exc:
        print(f"[jealousy] bond evidence skipped: {exc}")
    # one sighting is also a deed (a seen kiss writes both): keep the heavier per (rival, day)
    best = {}
    for e in sorted(ev, key=lambda x: (-x["weight"], x["source"], x["kind"], x["rival"])):
        best.setdefault((e["rival"], e["day"], e["standing"]), e)
    ev = sorted(best.values(), key=lambda x: (x["day"], x["kind"], x["rival"]))
    pos = 0.0
    by_rival = {}
    for e in ev:
        e["value"] = e["weight"] * _decay(e["age"], e["standing"])
        pos += e["value"]
        if e["rival"]:
            by_rival[e["rival"]] = by_rival.get(e["rival"], 0.0) + e["value"]
    neg = 0.0
    for e in re_:
        e["value"] = e["weight"] * _decay(e["age"])
        neg += e["value"]
    raw = max(0.0, pos - neg)
    out["raw"] = round(raw, 2)
    out["heat"] = max(0, min(HEAT_CAP, int(round(raw * multiplier(d)))))
    if pos > 0:
        out["rivals"] = {r: round(v / pos, 3) for r, v in sorted(by_rival.items())}
    out["evidence"] = ev
    out["reassurance"] = re_
    return out


def heat_all(conn, soul):
    """{beloved cid: heat(...)} for every beloved of the soul. Cheap when the soul has no evidence."""
    today = _today_ord(conn)
    return {b: heat(conn, soul, b, today=today) for b, _k in beloveds(conn, soul)}


def hottest(conn, soul):
    """(beloved cid, heat dict) of the beloved the soul burns most about, or (None, None)."""
    best = None
    for b, h in heat_all(conn, soul).items():
        if best is None or h["heat"] > best[1]["heat"]:
            best = (b, h)
    return best if best else (None, None)


def rival_heats(conn, soul, *, beloved_ids=None, today=None):
    """{rival cid: heat toward that rival}: every beloved's heat spread by the rival's share."""
    out = {}
    heats = (heat_all(conn, soul).values() if beloved_ids is None else
             (heat(conn, soul, b, today=today) for b in beloved_ids))
    for h in heats:
        for r, share in h["rivals"].items():
            if r == soul:
                continue
            out[r] = min(HEAT_CAP, out.get(r, 0) + int(round(h["heat"] * share)))
    return out


def burning_rival_heats(conn, soul_ids, *, today=None, min_heat=RIVAL_HEAT):
    """Bounded bulk reader for rumour warfare: {soul: {rival: heat}} for living non-player
    souls in `soul_ids` whose romantic rival heat reaches `min_heat`."""
    ids = sorted({str(s) for s in (soul_ids or ()) if s})
    if not ids:
        return {}
    if today is None:
        today = _today_ord(conn)
    cands = set()
    try:
        for (s,) in _rows(
                conn, "MATCH (s:Character)-[:HAS_MEMORY]->(m:MemoryNode) WHERE s.id IN $ids "
                      "AND (m.id STARTS WITH $p OR m.id STARTS WITH $p2) RETURN DISTINCT s.id",
                {"ids": ids, "p": _SIGHT_PREFIX, "p2": _LAUNDRY_JEAL_PREFIX}):
            cands.add(s)
    except Exception:
        pass
    try:
        min_m = (int(today) - HORIZON_DAYS) * 1440
        for (s,) in _rows(
                conn, "MATCH (s:Character)-[k:KNOWS_DEED]->(d:Deed) WHERE s.id IN $ids "
                      "AND d.kind IN $k AND d.minute >= $m AND coalesce(d.rumour, false) = false "
                      f"AND coalesce(k.via, '') <> 'saw_unknown' AND coalesce(k.via, '') <> 'told_unknown'{_DEED_FACT_CUT} "
                      "RETURN DISTINCT s.id",
                {"ids": ids, "k": sorted(DEED_WEIGHT), "m": min_m}):
            cands.add(s)
    except Exception:
        pass
    cands |= (_plural_household_souls(conn) & set(ids))
    out = {}
    for s in sorted(cands):
        if _is_player(conn, s):
            continue
        bel = [b for b, _k in beloveds(conn, s)]
        if not bel:
            continue
        rh = {r: hv for r, hv in rival_heats(conn, s, beloved_ids=bel, today=today).items() if hv >= min_heat}
        if rh:
            out[s] = rh
    return out


# ---------------------------------------------------------------------------
# OUTCOMES (existing doors)
# ---------------------------------------------------------------------------

def grievance_open(conn, soul, beloved):
    """marriage_strain's co-wife / concubine grievance: it reads HEAT, not a trait."""
    return heat(conn, soul, beloved)["heat"] >= GRIEVANCE_HEAT


def refusal_term(conn, soul, asker):
    """The bed's RULES answer (contact_engine.consent_mechanical): an opinion penalty for the soul who is asked
    to the bed by a beloved she burns about. 0 when the asker is no beloved of hers or the heat is below
    REFUSE_HEAT. It is a TERM in her own consent answer, never a refusal of its own."""
    try:
        if asker not in {b for b, _k in beloveds(conn, soul)}:
            return 0
        h = heat(conn, soul, asker)["heat"]
    except Exception as exc:
        print(f"[jealousy] refusal term skipped: {exc}")
        return 0
    if h < REFUSE_HEAT:
        return 0
    return min(90, h - REFUSE_HEAT + 20)


def confront_target(conn, soul):
    """The beloved an enriched soul may have it out with: (cid, heat) when the hottest heat reaches
    CONFRONT_HEAT, else None. No regard test: a loving wife may confront."""
    if _is_player(conn, soul) or not has_any_evidence(conn, soul):
        return None
    b, h = hottest(conn, soul)
    if b and h["heat"] >= CONFRONT_HEAT:
        return b, h["heat"]
    return None


def _is_player(conn, cid):
    """The player's heart is never scored (familiarity.py): no disposition scar, no autonomous rivalry. He can
    still be the beloved or the rival of others. A read failure counts as 'not the player'."""
    if not cid:
        return False
    try:
        from db import word
        return cid == word.player_id(conn)
    except Exception:
        return False


def _edge(conn, a, b, rel):
    row = _one(conn, f"MATCH (:Character {{id: $a}})-[r:{rel}]->(:Character {{id: $b}}) "
                     "RETURN coalesce(r.score, 0) ORDER BY r.score DESC LIMIT 1", {"a": a, "b": b})
    return int(row[0] or 0) if row else 0


def plot_targets(conn, soul, traits=()):
    """{cid: weight} of whom a jealous soul's 'jealousy' plot motive may name (plot_keep): needs the
    disposition at PLOT_D and a beloved's heat at PLOT_HEAT. The target is OPEN (user, 11-02), ranked by the
    soul's hatred of each: a RIVAL by her opinion of them (+ the rivalry edge, + a Vengeful nature); the
    PARTNER only where love has curdled (opinion <= CURDLED_OPINION). Vengeful-but-loving therefore names the
    rival; love curdled names the partner (and the rival too, by her hatred of them). plot_keep still decides
    who is REACHABLE (it only ranks the people in the keep)."""
    if jealousy_of(conn, soul) < PLOT_D:
        return {}
    out = {}
    vengeful = bool({"Vengeful", "Wrathful"} & set(traits or ()))
    heats = heat_all(conn, soul)
    held = set(heats)                       # every beloved of hers: never also counted a rival
    for b, h in heats.items():
        if h["heat"] < PLOT_HEAT:
            continue
        op_b = _edge(conn, soul, b, "OPINION_OF")
        if op_b <= CURDLED_OPINION:
            out[b] = max(out.get(b, 0), -op_b + 10)
        for r, share in h["rivals"].items():
            if r == soul or r in held:
                continue
            op_r = _edge(conn, soul, r, "OPINION_OF")
            isr = bool(_one(conn, "MATCH (:Character {id: $a})-[:IS_RIVAL]->(:Character {id: $b}) "
                                  "RETURN 1 AS x ORDER BY x LIMIT 1", {"a": soul, "b": r}))
            # a rival she LIKES is never a target: she must hate them (opinion below 0), have marked them
            # (IS_RIVAL), or be of a vengeful nature toward one she does not like.
            if not (op_r < 0 or isr or (vengeful and op_r <= 0)):
                continue
            w = max(0, -op_r) + (25 if isr else 0) + (15 if vengeful else 0) + int(share * 30)
            out[r] = max(out.get(r, 0), w)
    return out


def sync_rivals(conn, soul, *, beloved_ids=None, today=None, is_player=None):
    """IS_RIVAL toward every rival whose heat crosses RIVAL_HEAT (the existing rivalry door: a directed
    MERGE soul -> rival). Returns the rivals newly made. Writes; post-commit only."""
    made = []
    if is_player if is_player is not None else _is_player(conn, soul):
        return made                  # THE PLAYER'S HEART IS NEVER SCORED: no autonomous rivalry from him
    for r, hv in sorted(rival_heats(conn, soul, beloved_ids=beloved_ids, today=today).items()):
        if hv < RIVAL_HEAT:
            continue
        try:
            if _one(conn, "MATCH (x:Character {id: $a})-[:IS_RIVAL]->(y:Character {id: $b}) RETURN x.id",
                    {"a": soul, "b": r}):
                continue
            conn.execute("MATCH (x:Character {id: $a}), (y:Character {id: $b}) CREATE (x)-[:IS_RIVAL]->(y)",
                         {"a": soul, "b": r})
            made.append(r)
        except Exception as exc:
            print(f"[jealousy] rival {soul}->{r} skipped: {exc}")
    return made


def _plural_household_souls(conn):
    """Souls bound to someone who holds another bond too: a co-wife, a concubine beside a wife, a wife beside
    a concubine. Bounded by the (small) set of plural households; CONCUBINE_OF is a lazy table."""
    out = set()
    qs = ["MATCH (s:Character)-[:MARRIED_TO]->(o:Character)<-[:MARRIED_TO]-(t:Character) "
          "WHERE s.id <> t.id AND coalesce(s.is_dead, false) = false RETURN DISTINCT s.id",
          "MATCH (s:Character)-[:MARRIED_TO]->(o:Character)<-[:CONCUBINE_OF]-(t:Character) "
          "WHERE s.id <> t.id AND coalesce(s.is_dead, false) = false RETURN DISTINCT s.id",
          "MATCH (s:Character)-[:CONCUBINE_OF]->(o:Character)<-[:MARRIED_TO]-(t:Character) "
          "WHERE s.id <> t.id AND coalesce(s.is_dead, false) = false RETURN DISTINCT s.id",
          "MATCH (s:Character)-[:CONCUBINE_OF]->(o:Character)<-[:CONCUBINE_OF]-(t:Character) "
          "WHERE s.id <> t.id AND coalesce(s.is_dead, false) = false RETURN DISTINCT s.id"]
    for q in qs:
        try:
            out |= {r[0] for r in _rows(conn, q)}
        except Exception:
            pass
    return out


def has_any_evidence(conn, soul):
    """Cheap pre-check (a few LIMIT 1 reads): does the soul hold ANY sight memory, relevant deed or plural
    household bond that could feed a heat? The gate that replaced the old hard disposition cut-off - the
    curve scales the heat, this only keeps the passes off souls with nothing to burn about."""
    try:
        if _one(conn, "MATCH (s:Character {id: $s})-[:HAS_MEMORY]->(m:MemoryNode) "
                      "WHERE m.id STARTS WITH $p OR m.id STARTS WITH $p2 "
                      "RETURN m.id ORDER BY m.id LIMIT 1",
                {"s": soul, "p": _SIGHT_PREFIX, "p2": _LAUNDRY_JEAL_PREFIX}):
            return True
        if _one(conn, f"MATCH (s:Character {{id: $s}})-[:KNOWS_DEED]->(d:Deed) WHERE d.kind IN $k{_DEED_FACT_CUT} "
                      "RETURN d.id ORDER BY d.id LIMIT 1", {"s": soul, "k": sorted(DEED_WEIGHT)}):
            return True
    except Exception:
        pass
    return soul in _plural_household_souls(conn)


def weekly_rivals(conn, day_ord):
    """The weekly pass (lifecycle_engine step 4b): IS_RIVAL for the souls whose heat crosses RIVAL_HEAT. Only
    souls with something to burn about are read: the holders of a romantic sight memory, the holders of a
    KNOWS_DEED of a relevant kind (inside the horizon), and the souls of a plural household (a co-wife, a
    concubine). No disposition cut-off - the curve already scales the heat. The player is never read.
    -> [(soul, rival)] made."""
    if int(day_ord) % 7 != 5:
        return []
    from db import deeds, word
    pid = word.player_id(conn)
    today = _today_ord(conn)
    beloved_map, partners_of = {}, {}
    married, concs = set(), set()
    q_rel = ("MATCH (a:Character)-[:%s]->(b:Character) WHERE coalesce(a.is_dead, false) = false "
             "AND coalesce(b.is_dead, false) = false RETURN DISTINCT a.id, b.id")
    for rel, bag in (("MARRIED_TO", married), ("IS_LOVER", None), ("CONCUBINE_OF", concs)):
        try:
            for a, b in _rows(conn, q_rel % rel):
                if a == b:
                    continue
                beloved_map.setdefault(a, set()).add(b)
                beloved_map.setdefault(b, set()).add(a)
                if bag is not None:
                    bag.add((a, b))
                    if rel == "MARRIED_TO":
                        partners_of.setdefault(a, set()).add(b)
                    else:
                        partners_of.setdefault(b, set()).add(a)
        except Exception:
            pass
    if not beloved_map:
        return []
    by_soul = {}
    for s, b in _rows(
            conn, "MATCH (s:Character)-[:HAS_MEMORY]->(m:MemoryNode)-[:ABOUT_CHARACTER]->(b:Character) "
                  "WHERE m.id STARTS WITH $p AND coalesce(s.is_dead, false) = false "
                  "AND coalesce(b.is_dead, false) = false RETURN DISTINCT s.id, b.id", {"p": _SIGHT_PREFIX}):
        if s != pid and b in beloved_map.get(s, ()):
            by_soul.setdefault(s, set()).add(b)
    try:
        cut = " AND coalesce(k.via, '') <> 'saw_unknown' AND coalesce(k.via, '') <> 'told_unknown'"
        if deeds.has_word_cols(conn):
            cut += " AND coalesce(k.belief, '') <> 'disbelieved'"
        min_m = (min(int(day_ord), today) - HORIZON_DAYS) * 1440
        deed_hits = [
            (s, b, did) for s, b, did in _rows(
                conn, "MATCH (s:Character)-[k:KNOWS_DEED]->(d:Deed)<-[i:INVOLVED_IN]-(b:Character) "
                      "WHERE d.kind IN $k AND d.minute >= $m AND i.role IN $roles "
                      f"AND coalesce(d.rumour, false) = false AND coalesce(s.is_dead, false) = false "
                      f"AND coalesce(b.is_dead, false) = false AND s.id <> b.id{cut}{_DEED_FACT_CUT} "
                      "RETURN DISTINCT s.id, b.id, d.id",
                {"k": sorted(DEED_WEIGHT), "m": min_m,
                 "roles": ["actor", "partner", "other", "beneficiary", "receiver"]})
            if s != pid and b in beloved_map.get(s, ())]
        if deed_hits:
            cast = deeds.involved_bulk(conn, [d for _s, _b, d in deed_hits])
            for s, b, did in deed_hits:
                if not any(c == s for c, _r in cast.get(did, ())):
                    by_soul.setdefault(s, set()).add(b)
    except Exception as exc:
        print(f"[jealousy] deed holders skipped: {exc}")
    for s, b in married | concs | {(b, a) for a, b in concs}:
        if s != pid and b not in by_soul.get(s, ()) and (partners_of.get(b, set()) - {s}):
            if _standing_evidence(conn, s, b, today):
                by_soul.setdefault(s, set()).add(b)
    out = []
    for s in sorted(by_soul):
        for r in sync_rivals(conn, s, beloved_ids=sorted(by_soul[s]), today=today, is_player=False):
            out.append((s, r))
    return out


# ---------------------------------------------------------------------------
# SCARS at the extreme events
# ---------------------------------------------------------------------------

def _bond_scar_amount(conn, cid):
    try:
        row = _one(conn, "MATCH (c:Character {id: $c}) RETURN c.visible_traits, c.hidden_traits", {"c": cid})
        traits = set((row[0] or []) + (row[1] or [])) if row else set()
    except Exception:
        traits = set()
    if traits & set(EASY_TRAITS) or jealousy_of(conn, cid) <= EASY_D:
        return SCAR_BOND_EASY
    return SCAR_BOND


def on_bond_taken(conn, holder, taken):
    """`holder` took `taken` as a co-wife / a concubine: every OTHER living spouse and concubine of the holder
    is scarred (+2, +1 easy-going), the player excepted (his heart is never scored). Call AFTER the bond is
    written. Returns the souls scarred."""
    hit = []
    try:
        from db import religion_mechanics as rm
        for cid in sorted(set(rm.spouses_of(conn, holder)) | set(rm.concubines_of(conn, holder))):
            if cid in (taken, holder) or _is_player(conn, cid):
                continue
            scar(conn, cid, _bond_scar_amount(conn, cid), "partner took another")
            hit.append(cid)
    except Exception as exc:
        print(f"[jealousy] bond scar skipped: {exc}")
    return hit


# A scar happens ONCE per (knower, affair) / (knower, plot): a repeat learn, a belief upgrade or a second
# step of the same plot never scars again. A small bounded in-process ledger (the affair guard in
# deeds._reacted_to_affair already covers other occurrences of an affair across restarts).
_SCARRED = {}
_SCARRED_MAX = 4000


def _scar_key(knower, deed, inv):
    kind = deed.get("kind") or ""
    if kind == "intimacy":
        root = deed.get("part_of") or deed.get("id")
        return (knower, "affair", root)
    if kind in ("plot_begun", "conspired"):
        lead = next((c for c, r in inv if r == "actor"), "")
        return (knower, "plot", lead)
    return (knower, kind, deed.get("id"))


def on_laundry_intimacy_stain(conn, worker_cid, owner_cid, now_min, *, stain_at_min=None):
    """Add jealousy heat when `worker_cid` washes an intimacy-stained garment of a beloved
    `owner_cid` whom they did NOT couple with that day, scaled by `jealousy_of(conn, worker_cid)`."""
    d = jealousy_of(conn, worker_cid) if worker_cid else 50
    no = {"triggered": False, "heat": 0, "added": 0, "disposition": d, "band": "none"}
    if not worker_cid or not owner_cid or worker_cid == owner_cid or owner_cid not in {b for b, _k in beloveds(conn, worker_cid)}:
        return no
    now_day = _ord_of_minute(now_min)
    days = {now_day} | ({_ord_of_minute(stain_at_min)} if stain_at_min and int(stain_at_min) > 0 else set())
    try:
        for minute, r1, r2 in _rows(
                conn, "MATCH (a:Character {id: $a})-[i:INVOLVED_IN]->(d:Deed)<-[j:INVOLVED_IN]-(b:Character {id: $b}) "
                      "WHERE d.kind IN ['intimacy', 'one_night'] AND coalesce(d.rumour, false) = false "
                      "RETURN d.minute, i.role, j.role ORDER BY d.minute DESC LIMIT 12", {"a": worker_cid, "b": owner_cid}):
            if r1 in _COUPLE_ROLES and r2 in _COUPLE_ROLES and _ord_of_minute(minute) in days:
                return no
    except Exception:
        pass
    mem_id = f"{_LAUNDRY_JEAL_PREFIX}{owner_cid}_{now_day}_{worker_cid}"
    if not _one(conn, "MATCH (m:MemoryNode {id: $id}) RETURN m.id", {"id": mem_id}):
        from db import drama_engine as de
        conn.execute("CREATE (m:MemoryNode {id: $id, subjective_summary: $s, memory_type: 'long_term', "
                     "current_date: $d, current_time: $t, importance: 5, emotional_resonance: 6, moments: '', deed_id: ''})",
                     {"id": mem_id, "s": "I washed clothes soiled from a tryst that was not with me.",
                      "d": de.date_of_abs(int(now_min or 0)), "t": int(now_min or 0) % 1440})
        conn.execute("MATCH (c:Character {id: $c}), (m:MemoryNode {id: $m}) CREATE (c)-[:HAS_MEMORY]->(m)", {"c": worker_cid, "m": mem_id})
        conn.execute("MATCH (m:MemoryNode {id: $m}), (a:Character {id: $a}) CREATE (m)-[:ABOUT_CHARACTER]->(a)", {"m": mem_id, "a": owner_cid})
    h = heat(conn, worker_cid, owner_cid, today=now_day)
    return {"triggered": True, "heat": h["heat"], "added": int(round(W_LAUNDRY_INTIMACY * multiplier(d))),
            "disposition": d, "band": band_of(h["heat"])}


def on_deed_learned(conn, knower, deed, inv=None):
    """A soul LEARNED a deed (deeds.react, once per new knowledge, AFTER the stake is known: only the betrayed
    or the victim, never on a rumour or a retraction): scar the disposition at the extremes.
      * an intimacy deed marked married_other where the knower is wed to a doer ('betrayed'): +SCAR_AFFAIR;
      * a plot against the knower (plot_begun / conspired / poison / assault, the knower the victim) whose
        doer is the knower's own partner: +SCAR_PLOT.
    `deed` is react's deed dict and `inv` its cast (a deed id is also accepted and read). Once per (knower,
    affair root / plot lead). The player is never scarred. Never raises. Returns the amount scarred."""
    try:
        from db import deeds
        if not isinstance(deed, dict):
            deed = deeds.get(conn, deed)
        if not deed or deed.get("rumour"):
            return 0
        if _is_player(conn, knower):
            return 0
        kind = deed.get("kind") or ""
        if inv is None:
            inv = deeds.cast_of(conn, deed)
        doers = [c for c, r in inv if r in ("actor", "partner", "plotter")]
        if knower in doers:
            return 0
        if kind == "intimacy" and "married_other" in (deed.get("facts") or []):
            amt = SCAR_AFFAIR
        elif kind in ("plot_begun", "conspired", "poison", "assault") and (
                deed.get("victim_id") == knower or any(c == knower and r == "victim" for c, r in inv)):
            amt = SCAR_PLOT
        else:
            return 0
        partners = {b for b, _k in beloveds(conn, knower)}
        if not (set(doers) & partners):
            return 0
        key = _scar_key(knower, deed, inv)
        if key in _SCARRED:
            return 0
        _SCARRED[key] = True
        while len(_SCARRED) > _SCARRED_MAX:
            _SCARRED.pop(next(iter(_SCARRED)))
        scar(conn, knower, amt, f"learned {kind}")
        return amt
    except Exception as exc:
        print(f"[jealousy] deed scar skipped: {exc}")
        return 0


# ---------------------------------------------------------------------------
# THE SOUL'S OWN PROMPT LINE
# ---------------------------------------------------------------------------

def prompt_data(conn, soul):
    """[{beloved, beloved_name, rival, rival_name, band, heat}] for the beloveds the soul burns about at or
    above CONFRONT_HEAT, hottest first. Names are as the SOUL knows them (name_knowledge.knows_name); a rival
    whose name she does not know has rival_name ''. For the dialogue prompt's volatile side."""
    from db import name_knowledge as nk
    out = []
    for b, h in sorted(heat_all(conn, soul).items(), key=lambda kv: (-kv[1]["heat"], kv[0])):
        if h["heat"] < CONFRONT_HEAT:
            continue
        rival = ""
        if h["rivals"]:
            rival = sorted(h["rivals"].items(), key=lambda kv: (-kv[1], kv[0]))[0][0]

        def _nm(cid):
            if not cid:
                return ""
            try:
                if cid != soul and not nk.knows_name(conn, soul, cid):
                    return ""
            except Exception:
                return ""
            row = _one(conn, "MATCH (c:Character {id: $c}) RETURN c.name", {"c": cid})
            return (row[0] if row else "") or ""
        out.append({"beloved": b, "beloved_name": _nm(b), "rival": rival, "rival_name": _nm(rival),
                    "band": band_of(h["heat"]), "heat": h["heat"]})
    return out


def prompt_line(conn, soul):
    """The line for the soul's own dialogue prompt ('' while JEALOUS_LINE is the empty placeholder, or when
    she burns about no one). Read OUTSIDE the cached prefix (volatile turn-lines)."""
    import dialogue_dynamic_ext as ddx
    if not ddx.DYN_JEALOUS_LINE:
        return ""
    lines = []
    for d in prompt_data(conn, soul)[:2]:
        rival = (ddx.fill(ddx.DYN_JEALOUS_RIVAL_KNOWN, rival=d["rival_name"]) if d.get("rival_name")
                 else " " + ddx.DYN_JEALOUS_RIVAL_UNKNOWN)
        lines.append(ddx.fill(ddx.DYN_JEALOUS_LINE, band=d["band"],
                              band_word=BAND_WORDS.get(d["band"]) or d["band"],
                              beloved=d["beloved_name"] or "the one you love", rival=rival))
    return "".join(ln if ln.endswith("\n") else ln + "\n" for ln in lines)
