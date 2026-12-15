"""risings.py - macro economy M6: poverty politics (plan v2 points 11, 12, 13).

A poor, hungry, corrupt, hated NPC ruler builds PRESSURE; men remember who else
had a right; a contender may rise and take everything, or be crushed. It is meant
to be RARE and EARNED: a stable realm never sees one, a ruined one is at real
risk for years.

One monthly step per NPC ruler on his TOP title (the same top the debt store is
keyed by: highest tier, then id):

  1. PRESSURE   state["pressure"][top] = {"v", "m", "above", ...history}
        target = max 3-month unrest over his held counties / 2
               + 20 bankrupt / 10 indebted (npc_debt)
               + max corruption over his counties / 4
               + 10 per dearth/famine month in the last 6 (cap 20)
               + 10 when his direct vassal rulers' average OPINION_OF him < -20
               - renown / 2 - his vassals' average FEAR_OF him / 4
        v moves 10% a month toward the target. `above` counts the months at or
        above 60.
  2. CLAIM FROM POVERTY   v >= 50 and no contender: the nearest ELIGIBLE soul in
        death_engine.line_of_succession gains CLAIM_ON kind 'succession' on his
        top title, 10 years; at most once per ruler per 5 years.
  3. CONTENDERS   an unexpired CLAIM_ON on any of his titles, filtered (alive,
        adult, not the Player, not a secret lover's child, not a prisoner, not
        gaoled or outlawed, holding nothing above the target's tier, inside the
        target's realm), ordered by claim kind, then age, then id.
  4. A RISING   above >= 3, the realm top not at war, once per ruler per year:
        p = clamp(0.15 + (v - 60)/80 - dread/200, 0.05, 0.6) against h01.
        SUCCESS: every title of the deposed passes to the winner (lowest tier
        first) through titles.transfer inside ONE transaction (heirs refreshed,
        GOVERNS and the winner's claims struck), then post-commit: the title
        deeds, the deposed man's council released, the two become rivals, half
        the debt struck and the rest joined to the winner's seat, pressure reset
        to 30, a letter if the deposed was the player's liege or vassal.
        FAILURE: the contender's claims on his titles are struck ("crushed"),
        each held county's unrest -10, the ruler's vassals' FEAR_OF him +10.

Everything runs AFTER the month's commit with `day` passed explicitly, month-
stamped (state["risings_month"]) and keyed with h01, so finance_engine's
catch-up replay equals day-by-day. NPC rulers only: the player's own titles NEVER
rise in v1 (no ruler holding a Player is touched; no title the player holds can
change hands here). Every crossing, claim, rising and outcome is appended to
state["risings_log"] (capped RISINGS_LOG_KEEP) for the balance simulation.

Kuzu law kept: bulk reads, no LIMIT 1 without ORDER BY, every CLAIM_ON CREATE
writes every STRING column, no try/except inside the transaction (one block, one
rollback), money-free.
"""
import json
import zlib

# ---- knobs (tuned from the balance simulation) ----
PRESSURE_RATE = 0.10          # share of the gap to the target closed each month
PRESSURE_START = 0.0          # a ruler's record begins calm
UNREST_DIV = 2.0              # max 3-month unrest / 2
BANKRUPT_ADD, INDEBTED_ADD = 20, 10
CORRUPTION_DIV = 4.0          # max corruption over his counties / 4
FAMINE_MONTH_ADD, FAMINE_CAP, FAMINE_WINDOW = 10, 20, 6
VASSAL_OPINION_AT, VASSAL_OPINION_ADD = -20, 10
RENOWN_DIV, FEAR_DIV = 2.0, 4.0
CLAIM_AT = 50                 # pressure at which men remember who else had a right
RISE_AT = 60                  # months at/above this count toward a rising
RISE_MONTHS = 3
RISE_P_BASE, RISE_P_SPAN, RISE_P_DREAD = 0.15, 80.0, 200.0
RISE_P_MIN, RISE_P_MAX = 0.05, 0.6
RISE_RESET = 30               # pressure after a success
CLAIM_DAYS = 3650             # a claim from poverty lasts ten years
CLAIM_EVERY_DAYS = 5 * 365    # ... and a ruler gets one at most every five years
RISE_EVERY_DAYS = 365         # at most one roll a year per ruler
CRUSH_UNREST = 10             # each held county's unrest after a failed rising
CRUSH_FEAR = 10               # the vassals' FEAR_OF the ruler after a failed rising
RISINGS_LOG_KEEP = 300

STATE_KEY = "pressure"
LOG_KEY = "risings_log"
STAMP_KEY = "risings_month"
MARKS_KEY = "risings_marks"   # {"claim": {holder: day}, "rise": {holder: day}}
PLAYER_RISING_KEY = "player_rising"
RISING_DEADLINE_MIN, RISING_DEADLINE_MAX = 14, 21
POPULAR_UNREST_AT = 85
POPULAR_CRUSH_UNREST, POPULAR_CONCEDE_UNREST, POPULAR_CONCEDE_PRESSURE = 25, 30, 20
_RULER_ROLES = frozenset({"Ruler", "Count", "Duke", "King", "Emperor"})

_TIER_RANK = {"Count": 1, "Duke": 2, "King": 3, "Emperor": 4}
# Which claim is the stronger cause (lower first): a claim of blood, the church's
# word, a made-up claim, a forged one, a mere de jure right.
_KIND_RANK = {"succession": 0, "holy": 1, "fabricated": 2, "forged": 3, "de_jure": 4}


# ---------------------------------------------------------------------------
# Plumbing
# ---------------------------------------------------------------------------

def h01(key):
    return (zlib.crc32(str(key).encode()) % 100_000) / 100_000.0


def _rows(conn, q, p=None):
    res = conn.execute(q, p or {})
    out = []
    while res.has_next():
        out.append(res.get_next())
    return out


def _clamp(x, lo, hi):
    return max(lo, min(hi, x))


def _mkey(d):
    return f"{d.year:04d}-{d.month:02d}"


def log_event(state, day, kind, **kw):
    log = state.setdefault(LOG_KEY, [])
    entry = {"day": int(day), "kind": kind}
    entry.update(kw)
    log.append(entry)
    del log[:-RISINGS_LOG_KEEP]


# ---------------------------------------------------------------------------
# Pure arithmetic
# ---------------------------------------------------------------------------

def target_of(unrest3_max, debt_status, corruption_max, famine_months,
              vassal_opinion, renown, dread):
    """The pressure a ruler's realm is pushing toward, 0..100.
    vassal_opinion is the average OPINION_OF his direct vassals hold of him, or
    None when he has none."""
    t = float(unrest3_max or 0) / UNREST_DIV
    if debt_status == "bankrupt":
        t += BANKRUPT_ADD
    elif debt_status == "indebted":
        t += INDEBTED_ADD
    t += float(corruption_max or 0) / CORRUPTION_DIV
    t += min(FAMINE_CAP, FAMINE_MONTH_ADD * int(famine_months or 0))
    if vassal_opinion is not None and vassal_opinion < VASSAL_OPINION_AT:
        t += VASSAL_OPINION_ADD
    t -= float(renown or 0) / RENOWN_DIV
    t -= max(0.0, float(dread or 0)) / FEAR_DIV
    return _clamp(t, 0.0, 100.0)


def step_toward(v, target):
    return round(float(v) + (float(target) - float(v)) * PRESSURE_RATE, 2)


def rise_p(v, dread):
    return _clamp(RISE_P_BASE + (float(v) - RISE_AT) / RISE_P_SPAN
                  - max(0.0, float(dread or 0)) / RISE_P_DREAD, RISE_P_MIN, RISE_P_MAX)


def claim_rank(kind):
    return _KIND_RANK.get(str(kind or ""), 9)


def age_on(dob, d):
    if dob is None:
        return None
    return d.year - dob.year - ((d.month, d.day) < (dob.month, dob.day))


# ---------------------------------------------------------------------------
# Reads (bulk)
# ---------------------------------------------------------------------------

def _holdings(conn):
    """({holder cid: {name, player, titles: [(tid, tier, name, law)]}}) of every
    living holder, titles sorted lowest tier first (tier rank, id)."""
    out = {}
    for cid, name, roles, tid, tier, tname, law in _rows(
            conn, "MATCH (c:Character)-[:HOLDS_TITLE]->(t:TitleNode) "
                  "WHERE coalesce(c.is_dead, false) = false "
                  "RETURN c.id, c.name, c.roles, t.id, t.tier, t.name, "
                  "coalesce(t.succession_law, '') ORDER BY c.id, t.id"):
        h = out.setdefault(cid, {"name": name or "", "player": False, "titles": []})
        if "Player" in [str(r) for r in (roles or [])]:
            h["player"] = True
        h["titles"].append((tid, tier or "Count", tname or tid, law or ""))
    for h in out.values():
        h["titles"].sort(key=lambda x: (_TIER_RANK.get(x[1], 9), x[0]))
    return out


def top_of(titles):
    """The ruler's top title (the debt store's key): highest tier, then id (the
    finance engine's own rule). `titles` is a holder's list from _holdings."""
    return max(titles, key=lambda x: (_TIER_RANK.get(x[1], 0), x[0]))


def _county_book(conn):
    """{count title id: (capital location id, blob dict)}."""
    out = {}
    for tid, lid, blob in _rows(
            conn, "MATCH (t:TitleNode {tier: 'Count'})-[:CAPITAL_LOCATION]->"
                  "(l:LocationNode) RETURN t.id, l.id, l.blob ORDER BY t.id, l.id"):
        if tid in out:
            continue
        try:
            b = json.loads(blob) if blob else {}
        except (TypeError, ValueError):
            b = {}
        out[tid] = (lid, b if isinstance(b, dict) else {})
    return out


def _regard(conn, table, pairs):
    """{(frm, to): score} for the wanted directed pairs, in one scan."""
    if not pairs:
        return {}
    frms = sorted({a for a, _b in pairs})
    tos = sorted({b for _a, b in pairs})
    out = {}
    for a, b, s in _rows(
            conn, f"MATCH (x:Character)-[r:{table}]->(y:Character) "
                  "WHERE x.id IN $f AND y.id IN $t RETURN x.id, y.id, r.score",
            {"f": frms, "t": tos}):
        if (a, b) in pairs:
            out[(a, b)] = int(s or 0)
    return out


def _all_claims(conn):
    """[(cid, tid, kind, since, expires)] - every CLAIM_ON edge. Empty when the
    table does not exist (a never-booted world)."""
    try:
        return [(r[0], r[1], r[2] or "", int(r[3] or 0), int(r[4] or 0))
                for r in _rows(conn, "MATCH (c:Character)-[cl:CLAIM_ON]->(t:TitleNode) "
                                     "WHERE coalesce(c.is_dead, false) = false "
                                     "RETURN c.id, t.id, cl.kind, cl.since_day, "
                                     "cl.expires_day ORDER BY c.id, t.id")]
    except Exception:
        return []


def _pressed(conn, cid, ruler_titles, target_top):
    """True when an active depose plot (C8) presses `cid`'s claim on one of the
    ruler's titles with an ADULT hand behind it (plot_depose.claim_pressed_for).
    Ruling c8.0 A: a pressed claim lifts the two dormant-claim filters (a secret
    lover's child, a minor) - the child is seated under Epic A regency."""
    try:
        from db import plot_depose
        return any(plot_depose.claim_pressed_for(conn, cid, t)
                   for t in sorted(ruler_titles or (target_top,)) if t)
    except Exception as exc:
        print(f"[risings] pressed-claim read skipped: {exc}")
        return False


def eligible(conn, cids, target_top, target_tier, d, d_ord, holdings, realm_top=None,
             ruler_titles=None):
    """The subset of `cids` who may contend for the title `target_top` (a ruler's
    top title of tier `target_tier`): alive, adult, not the Player, not a secret
    lover's child, not a prisoner, not gaoled or outlawed, holding no title of a
    higher tier than the target, inside the target's realm. A landless soul is
    kin by construction (a claim from blood) and counts as inside it.
    The two dormant-claim filters (a minor; a secret lover's child) are lifted
    for a claim a depose plot PRESSES with an adult kingmaker behind it (c8.0 A);
    with no such plot nothing changes."""
    cids = sorted({c for c in cids if c})
    if not cids:
        return set()
    from db import ages
    from db import death_engine as de
    from db import lieges
    ok = set()
    for cid, dob, roles in _rows(
            conn, "MATCH (c:Character) WHERE c.id IN $ids AND "
                  "coalesce(c.is_dead, false) = false RETURN c.id, c.dob, c.roles",
            {"ids": cids}):
        if "Player" in [str(r) for r in (roles or [])]:
            continue
        age = age_on(dob, d)
        if age is None:
            continue
        if age < ages.ADULT_AGE and not _pressed(conn, cid, ruler_titles, target_top):
            continue
        ok.add(cid)
    if not ok:
        return set()
    try:
        held = {r[0] for r in _rows(
            conn, "MATCH (c:Character)-[:PRISONER_OF]->(:TitleNode) "
                  "WHERE c.id IN $ids RETURN DISTINCT c.id", {"ids": sorted(ok)})}
        ok -= held
    except Exception:
        pass                         # a world from before the dungeon
    try:
        bad = {r[0] for r in _rows(
            conn, "MATCH (c:Character) WHERE c.id IN $ids AND "
                  "(coalesce(c.gaoled_until_day, 0) > $d OR coalesce(c.outlawed, false)) "
                  "RETURN c.id", {"ids": sorted(ok), "d": int(d_ord)})}
        ok -= bad
    except Exception:
        pass                         # justice columns are lazy
    rank_cap = _TIER_RANK.get(target_tier, 1)
    for cid in sorted(ok):
        h = holdings.get(cid)
        if h and h["titles"]:
            top = top_of(h["titles"])
            if _TIER_RANK.get(top[1], 0) > rank_cap:
                ok.discard(cid)
                continue
            if realm_top is not None and lieges.realm_top_title(conn, top[0]) != realm_top:
                ok.discard(cid)
                continue
        if cid in ok and de.is_secret_lover_child(conn, cid)                 and not _pressed(conn, cid, ruler_titles, target_top):
            ok.discard(cid)
    return ok


def contenders_of(conn, ruler_titles, target_top, target_tier, d, d_ord, holdings,
                  claims, realm_top):
    """Ordered contenders against a ruler: [(cid, tid, kind)] best first (claim
    kind rank, then age - older first, then id). One row per soul (his best
    claim). `ruler_titles` is the set of the ruler's title ids. A claim a depose
    plot presses (C8, c8.0 A) sorts AHEAD of the unpressed ones, so a rising
    rallies behind the active pretender; with no plot the order is unchanged."""
    best = {}
    for cid, tid, kind, _since, exp in claims:
        if tid not in ruler_titles:
            continue
        if exp and exp < d_ord:
            continue                 # expired
        cur = best.get(cid)
        if cur is None or claim_rank(kind) < claim_rank(cur[1]):
            best[cid] = (tid, kind)
    if not best:
        return []
    ok = eligible(conn, list(best), target_top, target_tier, d, d_ord, holdings,
                  realm_top=realm_top, ruler_titles=ruler_titles)
    if not ok:
        return []
    dobs = {r[0]: r[1] for r in _rows(
        conn, "MATCH (c:Character) WHERE c.id IN $ids RETURN c.id, c.dob",
        {"ids": sorted(ok)})}
    rows = []
    for cid in ok:
        tid, kind = best[cid]
        dob = dobs.get(cid)
        pressed = 0 if _pressed(conn, cid, ruler_titles, target_top) else 1
        rows.append((pressed, claim_rank(kind), dob is None, dob.toordinal() if dob else 0,
                     cid, tid, kind))
    rows.sort()
    return [(cid, tid, kind) for _p, _r, _n, _o, cid, tid, kind in rows]


# ---------------------------------------------------------------------------
# The monthly step
# ---------------------------------------------------------------------------

def month_step(conn, state, d, d_ord, econ=None):
    """One month of poverty politics. Call AFTER the month's commit with the
    simulated date. Mutates `state` (the caller saves it). Returns a summary
    {"pressure": n rulers judged, "claims": [...], "risings": [...]}; a replayed
    month (already stamped) returns {} and changes nothing."""
    out = {"pressure": 0, "claims": [], "risings": [], "crushed": []}
    mkey = _mkey(d)
    if (state.get(STAMP_KEY) or "") >= mkey:
        return {}
    state[STAMP_KEY] = mkey
    from db import npc_debt
    try:
        from db import war_engine
        # ensure_schema, NOT configure(): configure() also runs
        # _sync_player_top_strength once per connection, which rewrites the
        # player's TitleNode.military_strength (and mil_cap) at whatever month
        # boundary happens to be this connection's first. The banditry baseline
        # reads that column, so a day-by-day pass and a one-call jump (and a
        # second jump on the same connection, which no longer syncs at all)
        # then drifted apart by ~0.1 banditry (probe_finances section G,
        # county_blobs). The sweep must not hide a per-connection write; the
        # war schema is all a rising needs from war_engine.
        war_engine.ensure_schema(conn)
    except Exception as exc:
        print(f"[risings] war schema unavailable: {exc}")
    if econ is None:
        try:
            from db import econ as _econ
            econ = _econ.load(conn)
        except Exception:
            econ = None
    holdings = _holdings(conn)
    book = _county_book(conn)
    from db import lieges
    lieges_map = lieges.lieges_of(conn)
    pid = lieges.player_id(conn)
    rulers = {c: h for c, h in holdings.items() if h["titles"]}
    # direct vassals: souls whose liege is this ruler
    vassals_of = {}
    for v, l in lieges_map.items():
        if l in rulers and v != l:
            vassals_of.setdefault(l, []).append(v)
    op_pairs = {(v, r) for r, vs in vassals_of.items() for v in vs}
    opinion = _regard(conn, "OPINION_OF", op_pairs)
    fear = _regard(conn, "FEAR_OF", op_pairs)
    unrest = state.setdefault("unrest", {})
    renown = state.get("renown") or {}
    pres = state.setdefault(STATE_KEY, {})
    marks = state.setdefault(MARKS_KEY, {"claim": {}, "rise": {}})
    marks.setdefault("claim", {})
    marks.setdefault("rise", {})

    # ---- 1. pressure -------------------------------------------------------
    tops = {}
    for cid in sorted(rulers):
        top = top_of(rulers[cid]["titles"])
        tops[cid] = top
        tid = top[0]
        rec = pres.get(tid)
        if rec is None:
            rec = {"v": PRESSURE_START, "m": "", "above": 0, "u3": {}, "fam": [],
                   "dread": 0.0}
            pres[tid] = rec
        if (rec.get("m") or "") >= mkey:
            continue
        counties = [t for t in rulers[cid]["titles"] if t[1] == "Count"]
        u3 = rec.setdefault("u3", {})
        keep = {}
        u_max = 0.0
        c_max = 0
        famine = False
        for ctid, _tier, _n, _law in counties:
            hist = (list(u3.get(ctid) or []) + [int(unrest.get(ctid, 0))])[-3:]
            keep[ctid] = hist
            u_max = max(u_max, sum(hist) / float(len(hist)))
            lid, blob = book.get(ctid, (None, {}))
            try:
                c_max = max(c_max, int(blob.get("corruption") or 0))
            except (TypeError, ValueError):
                pass
            if lid and econ is not None:
                try:
                    from db import econ as _econ_m
                    from db import econ_catalog as ec
                    if _econ_m.band_of(econ, lid) in (ec.BAND_DEARTH, ec.BAND_FAMINE):
                        famine = True
                except Exception:
                    pass
        rec["u3"] = keep
        fam = (list(rec.get("fam") or []) + [1 if famine else 0])[-FAMINE_WINDOW:]
        rec["fam"] = fam
        vs = vassals_of.get(cid) or []
        vop = (sum(opinion.get((v, cid), 0) for v in vs) / float(len(vs))) if vs else None
        dread = (sum(fear.get((v, cid), 0) for v in vs) / float(len(vs))) if vs else 0.0
        rec["dread"] = round(max(0.0, dread), 2)
        status = (_player_debt_status(state, tid, cid) if rulers[cid]["player"]
                  else npc_debt.status_of(state, tid))
        tgt = target_of(u_max, status, c_max, sum(fam), vop,
                        renown.get(tid, 0), dread)
        prev = float(rec.get("v") or 0.0)
        rec["v"] = step_toward(prev, tgt)
        rec["m"] = mkey
        rec["target"] = round(tgt, 2)
        rec["above"] = int(rec.get("above") or 0) + 1 if rec["v"] >= RISE_AT else 0
        out["pressure"] += 1
        for line in (CLAIM_AT, RISE_AT):
            if prev < line <= rec["v"]:
                log_event(state, d_ord, "pressure", dir="up", at=line, ruler=cid,
                          tid=tid, v=rec["v"], target=rec["target"])
            elif rec["v"] < line <= prev:
                log_event(state, d_ord, "pressure", dir="down", at=line, ruler=cid,
                          tid=tid, v=rec["v"], target=rec["target"])
    # a record for a title that is no ruler's top any more is dead weight
    live_tops = {t[0] for t in tops.values()}
    for tid in sorted(pres):
        if tid not in live_tops:
            pres.pop(tid, None)

    _check_liege_bankruptcy(conn, state, pid, lieges_map, tops, d_ord, marks)

    # ---- 2/3/4. claims, contenders, risings ---------------------------------
    hot = [c for c in sorted(rulers) if float(pres[tops[c][0]].get("v") or 0) >= CLAIM_AT]
    if not hot:
        return out
    claims = _all_claims(conn)
    wars_box = [None]
    touched = set()          # deposed or raised this month: their books are stale
    for cid in hot:
        top = tops[cid]
        tid, tier = top[0], top[1]
        rec = pres[tid]
        held_ids = {t[0] for t in rulers[cid]["titles"]}
        realm_top = lieges.realm_top_title(conn, tid)
        cons = contenders_of(conn, held_ids, tid, tier, d, d_ord, holdings, claims,
                             realm_top)
        # --- claims from poverty
        if not cons and float(rec["v"]) >= CLAIM_AT \
                and d_ord - int(marks["claim"].get(cid, -10 ** 9)) >= CLAIM_EVERY_DAYS:
            who = _mint_claim(conn, state, d, d_ord, cid, top, rulers[cid], holdings,
                              claims, realm_top)
            if who:
                marks["claim"][cid] = d_ord
                out["claims"].append({"ruler": cid, "claimant": who, "tid": tid})
                claims = _all_claims(conn)
                cons = contenders_of(conn, held_ids, tid, tier, d, d_ord, holdings,
                                     claims, realm_top)
        if rulers[cid]["player"]:
            _player_month_rising(conn, state, d_ord, cid, rulers[cid], top, rec, cons,
                                 holdings, lieges_map, book, realm_top, marks, wars_box, out)
            continue
        # --- a rising (NPC)
        if not cons or int(rec.get("above") or 0) < RISE_MONTHS:
            continue
        if cid in touched or cons[0][0] in touched:
            continue
        if d_ord - int(marks["rise"].get(cid, -10 ** 9)) < RISE_EVERY_DAYS:
            continue
        wars_top = _load_wars_top(conn, wars_box)
        if wars_top is None:
            return out
        if (tid in wars_top or realm_top in wars_top) and not _wartime_rising_allowed(conn, state, tid, realm_top):
            continue                 # the realm is at war: nobody rises unless broke or losing badly
        marks["rise"][cid] = d_ord
        p = rise_p(rec["v"], rec.get("dread") or 0.0)
        roll = h01(f"rising|{cid}|{d_ord}")
        winner, ctid, ckind = cons[0]
        if roll < p:
            res = _success(conn, state, d, d_ord, mkey, cid, rulers[cid], top,
                           winner, ckind, p, roll, holdings, lieges_map, pid,
                           vassals_of)
            if res:
                out["risings"].append(res)
                touched.update((cid, winner))
        else:
            res = _failure(conn, state, d_ord, cid, rulers[cid], top, winner, ckind,
                           p, roll, vassals_of, pid)
            out["crushed"].append(res)
        claims = _all_claims(conn)
    return out


# ---------------------------------------------------------------------------
# Claims from poverty
# ---------------------------------------------------------------------------

def _mint_claim(conn, state, d, d_ord, ruler, top, rholdings, holdings, claims,
                realm_top):
    """The nearest eligible soul in the ruler's line of succession gains a
    succession CLAIM_ON on the ruler's top title. Returns his id or None."""
    from db import death_engine as de
    tid, tier, _name, law = top
    line = [c for c in de.line_of_succession(conn, ruler, law) if c != ruler]
    if not line:
        return None
    ok = eligible(conn, line, tid, tier, d, d_ord, holdings, realm_top=realm_top)
    live = {c for c, t, _k, _s, exp in claims
            if t == tid and (not exp or exp >= d_ord)}
    for cid in line:
        if cid not in ok or cid in live:
            continue
        conn.execute(
            "MATCH (c:Character {id: $c}), (t:TitleNode {id: $t}) "
            "CREATE (c)-[:CLAIM_ON {kind: 'succession', since_day: $d, "
            "expires_day: $e}]->(t)",
            {"c": cid, "t": tid, "d": int(d_ord), "e": int(d_ord) + CLAIM_DAYS})
        log_event(state, d_ord, "claim", ruler=ruler, claimant=cid, tid=tid,
                  v=(state.get(STATE_KEY) or {}).get(tid, {}).get("v"))
        return cid
    return None


# ---------------------------------------------------------------------------
# A failed rising
# ---------------------------------------------------------------------------

def _failure(conn, state, d_ord, ruler, rholdings, top, contender, ckind, p, roll,
             vassals_of, pid):
    tid = top[0]
    held = [t[0] for t in rholdings["titles"]]
    conn.execute("MATCH (c:Character {id: $c})-[cl:CLAIM_ON]->(t:TitleNode) "
                 "WHERE t.id IN $ts DELETE cl", {"c": contender, "ts": held})
    unrest = state.setdefault("unrest", {})
    for ctid, tier, _n, _l in rholdings["titles"]:
        if tier == "Count":
            unrest[ctid] = max(0, int(unrest.get(ctid, 0)) - CRUSH_UNREST)
    try:
        from db import drama_engine
        for v in vassals_of.get(ruler) or []:
            drama_engine._bump_edge(conn, v, ruler, "FEAR_OF", CRUSH_FEAR)
    except Exception as exc:
        print(f"[risings] fear after a crushed rising skipped: {exc}")
    log_event(state, d_ord, "crushed", ruler=ruler, contender=contender, tid=tid,
              claim=ckind, p=round(p, 3), roll=round(roll, 3))
    _tell_realm(conn, state, ruler, top, rholdings, contender, "", False, pid)
    return {"ruler": ruler, "contender": contender, "tid": tid}


# ---------------------------------------------------------------------------
# A successful rising
# ---------------------------------------------------------------------------

def _success(conn, state, d, d_ord, mkey, ruler, rholdings, top, winner, ckind, p,
             roll, holdings, lieges_map, pid, vassals_of):
    """Depose `ruler`: every title he holds passes to `winner`. Returns the
    outcome dict, or None when the transaction rolled back (nothing changed)."""
    from db import council_engine as ce
    from db import death_engine as de
    from db import lieges
    from db import npc_debt
    from db import titles as titles_m
    held = list(rholdings["titles"])                 # lowest tier first
    held_ids = [t[0] for t in held]
    top_tid = top[0]
    old_fort = _seat_fort_of(conn, top_tid)
    winner_old = holdings.get(winner)
    winner_old_top = top_of(winner_old["titles"])[0] if winner_old and winner_old["titles"] else None
    # who the player is to the deposed - read BEFORE the chain changes
    direct = bool(pid) and (lieges_map.get(pid) == ruler or lieges_map.get(ruler) == pid)
    in_realm = _in_player_realm(conn, pid, top_tid)
    sworn = [r[0] for r in _rows(
        conn, "MATCH (c:Character) WHERE coalesce(c.council_of, '') = $g "
              "AND coalesce(c.is_dead, false) = false AND c.id <> $g RETURN c.id "
              "ORDER BY c.id", {"g": ruler})]
    descs = _transfer_titles_tx(conn, held_ids, winner, d_ord, state=state, ruler=ruler, top_tid=top_tid)
    if descs is None:
        return None

    # ---- post-commit ---------------------------------------------------------
    _post_transfer(conn, state, ruler, winner, descs, sworn=sworn)
    _tidy_after(conn, ruler, winner, held, holdings)
    new_top = _top_tid(_holdings_of(conn, winner), top_tid)
    _move_into_seat(conn, winner, new_top)
    _relocate_deposed(conn, state, ruler, old_fort, d_ord, usurper=winner)
    # the debt: half struck, the rest joins the winner's seat
    struck = npc_debt.discharge_half(state, top_tid, d_ord,
                                     why="the ruler was deposed")
    npc_debt.merge_into(state, top_tid, new_top, d_ord)
    if winner_old_top:
        npc_debt.merge_into(state, winner_old_top, new_top, d_ord)
    pres = state.setdefault(STATE_KEY, {})
    for old in {top_tid, winner_old_top} - {new_top, None}:
        pres.pop(old, None)
    pres[new_top] = {"v": float(RISE_RESET), "m": mkey, "above": 0, "u3": {},
                     "fam": [], "dread": 0.0}
    log_event(state, d_ord, "rising", ruler=ruler, winner=winner, tid=top_tid,
              titles=held_ids, claim=ckind, p=round(p, 3), roll=round(roll, 3),
              debt_struck=int(struck), new_top=new_top)
    _tell(conn, state, ruler, rholdings, winner, top, direct, in_realm, pid, d_ord)
    return {"ruler": ruler, "winner": winner, "titles": held_ids, "new_top": new_top,
            "debt_struck": int(struck), "sworn": sworn}


def _holdings_of(conn, cid):
    return [(r[0], r[1]) for r in _rows(
        conn, "MATCH (c:Character {id: $c})-[:HOLDS_TITLE]->(t:TitleNode) "
              "RETURN t.id, t.tier ORDER BY t.id", {"c": cid})]


def _top_tid(held, default=""):
    return max(held, key=lambda x: (_TIER_RANK.get(x[1], 0), x[0]))[0] if held else default

def _post_transfer(conn, state, ruler, winner, descs, *, sworn=None):
    from db import council_engine as ce, drama_engine, life_deeds, titles as titles_m
    for desc in descs:
        try: life_deeds.title_transfer(conn, desc)
        except Exception as exc: print(f"[risings] title deed skipped: {exc}")
        titles_m.on_transferred(conn, desc, fin_state=state)
    for seat in (("steward", "marshal") if sworn else ()):
        ce._drop_finance_snaps(state, seat, set(sworn))
    try: drama_engine._ensure_flag_edge(conn, ruler, winner, "IS_RIVAL")
    except Exception as exc: print(f"[risings] rivalry skipped: {exc}")

def _transfer_titles_tx(conn, ids, winner, d_ord, *, state=None, ruler="", top_tid="", unplace=False):
    from db import death_engine as de, temperament, titles as titles_m
    temperament.seat(conn, winner)
    if unplace: conn.execute("MATCH (c:Character {id: $c}) SET c.is_placeholder = false", {"c": winner})
    try: conn.execute("BEGIN TRANSACTION")
    except Exception as exc: print(f"[risings] no transaction, no rising: {exc}"); return None
    try:
        descs = [titles_m.transfer(conn, tid, winner, "deposed", int(d_ord)) for tid in ids]
        for tid in ids:
            conn.execute("MATCH (c:Character {id: $c})-[cl:CLAIM_ON]->(t:TitleNode {id: $t}) DELETE cl", {"c": winner, "t": tid})
            conn.execute("MATCH (:Character)-[g:GOVERNS]->(t:TitleNode {id: $t}) DELETE g", {"t": tid})
            de.refresh_heirs(conn, tid)
        conn.execute("COMMIT"); return descs
    except Exception as exc:
        try: conn.execute("ROLLBACK")
        except Exception: pass
        print(f"[risings] rising of {winner} against {ruler} rolled back: {exc}")
        if isinstance(state, dict): log_event(state, d_ord, "rolled_back", ruler=ruler, contender=winner, tid=top_tid, why=str(exc)[:120])
        return None
def _seat_fort_of(conn, tid):
    try:
        from db import manpower, titles as titles_m
        f = titles_m._fort_of_county(conn, manpower.county_of_title(conn, tid)) if tid else None
        if f and _rows(conn, "MATCH (l:LocationNode {id: $l}) WHERE l.type IN ['Fortification','Settlement','Village'] RETURN l.id", {"l": f}): return f
    except Exception: pass
    return None
def _move_to_place(conn, cid, dest):
    from db import titles as titles_m
    if not dest or not titles_m.move_residence(conn, cid, dest): return False
    try:
        import move_engine; move_engine.place_npc(cid, dest)
        for (sid,) in _rows(conn, "MATCH (c:Character) WHERE coalesce(c.serves_cid, '') = $id AND coalesce(c.is_dead, false) = false RETURN c.id", {"id": cid}):
            move_engine.place_npc(sid, dest)
    except Exception: pass
    return True
def _move_into_seat(conn, winner, new_top):
    try:
        if not _rows(conn, "MATCH (c:Character {id: $c}) WHERE 'Player' IN c.roles RETURN c.id", {"c": winner}): _move_to_place(conn, winner, _seat_fort_of(conn, new_top))
    except Exception as exc: print(f"[risings] winner's move skipped: {exc}")

def _relocate_deposed(conn, state, ruler, old_fort, d_ord, usurper=""):
    """OI-2285: move landless deposed NPC out of lost seat (kin -> usurper's rival -> town) & register seekers."""
    try:
        if not ruler or _holdings_of(conn, ruler): return
        rr = _rows(conn, "MATCH (c:Character {id: $c}) RETURN c.name, coalesce(c.dynasty, ''), coalesce(c.is_noble, false), c.roles, coalesce(c.is_dead, false)", {"c": ruler})
        if not rr or rr[0][4] or "Player" in [str(x) for x in (rr[0][3] or [])]: return
        from db import finance_engine as fe, houses, knights, seekers
        r_house = houses.house_of_row(rr[0][1] or "", rr[0][0] or "", bool(rr[0][2]), True)
        kin = {r[0] for r in _rows(conn, "MATCH (:Character {id: $c})-[:IS_PARENT_OF]-(k:Character) WHERE coalesce(k.is_dead, false) = false RETURN k.id", {"c": ruler})}
        riv = {r[0] for r in _rows(conn, "MATCH (k:Character)-[:IS_RIVAL]-(:Character {id: $u}) WHERE coalesce(k.is_dead, false) = false RETURN k.id", {"u": usurper})} if usurper else set()
        by_c = {}
        for cid, nm, dyn, nob, tid, tier in _rows(conn, "MATCH (c:Character)-[:HOLDS_TITLE]->(t:TitleNode) WHERE c.id <> $r AND coalesce(c.is_dead, false) = false RETURN c.id, c.name, coalesce(c.dynasty, ''), coalesce(c.is_noble, false), t.id, t.tier ORDER BY c.id, t.id", {"r": ruler}):
            if cid != usurper: by_c.setdefault(cid, (nm or "", dyn or "", bool(nob), []))[3].append((tid, tier or "Count"))
        dest = next((f for pred in (lambda c, v: c in kin or (r_house and houses.house_of_row(v[1], v[0], v[2], True) == r_house), lambda c, _v: c in riv)
                     for cid in sorted(by_c) if pred(cid, by_c[cid]) for f in [_seat_fort_of(conn, _top_tid(by_c[cid][3]))] if f and f != old_fort), None)
        _move_to_place(conn, ruler, dest or knights._fallback_settlement_outside_fort(conn, old_fort))
        st = state if isinstance(state, dict) else fe._load_state(conn)
        seekers.leave_service(conn, st, ruler, usurper, "seek_fortune", int(d_ord))
        if not isinstance(state, dict): fe._save_state(conn, st)
    except Exception as exc: print(f"[risings] deposed relocation skipped: {exc}")

def relocate_player_seat(conn, pid: str, new_top_tid: str, d_ord: int) -> bool:
    """Contract A: relocate player residence when primary county is lost while keeping another title."""
    try:
        from db import titles as titles_m
        counts = [t for t, tier in _holdings_of(conn, pid) if tier == "Count"]
        pick = new_top_tid if new_top_tid in counts else (titles_m.primary_seat(conn, pid)[0] if counts else new_top_tid)
        return _move_to_place(conn, pid, _seat_fort_of(conn, pick) or _seat_fort_of(conn, new_top_tid))
    except Exception as exc:
        print(f"[risings] player seat relocation skipped: {exc}"); return False


def _tidy_after(conn, ruler, winner, held, holdings):
    """The labels a new throne and a lost one leave behind (mirrors
    death_engine.resolve_succession for the winner): his style and roles follow
    his highest title, and the deposed man's sons lose an 'Heir' label no line
    gives them any more."""
    from db import death_engine as de
    try:
        now = _holdings_of(conn, winner)
        if now:
            tier = max((t[1] for t in now), key=lambda x: _TIER_RANK.get(x, 0))
            row = _rows(conn, "MATCH (c:Character {id: $c}) RETURN c.name, c.roles, "
                              "c.gender, 'Player' IN c.roles", {"c": winner})
            if row and not row[0][3]:
                name, roles, gender = row[0][0], [str(r) for r in (row[0][1] or [])], row[0][2]
                new_roles = [r for r in roles if r != "Heir"]
                for role in ("Ruler", tier):
                    if role not in new_roles:
                        new_roles.append(role)
                if new_roles != roles:
                    conn.execute("MATCH (c:Character {id: $c}) SET c.roles = $r",
                                 {"c": winner, "r": new_roles})
                prev_rank = max((_TIER_RANK.get(t[1], 0) for t in
                                 (holdings.get(winner) or {"titles": []})["titles"]),
                                default=0)
                if _TIER_RANK.get(tier, 0) > prev_rank:
                    styled = de._style_name(name, tier, gender)
                    if styled and styled != name:
                        conn.execute("MATCH (c:Character {id: $c}) SET c.name = $n",
                                     {"c": winner, "n": styled})
    except Exception as exc:
        print(f"[risings] winner's style skipped: {exc}")
    try:
        for kid in de._kids_of(conn, ruler):
            kc = kid["cid"]
            if kid.get("player") or kid.get("dead"):
                continue
            krow = _rows(conn, "MATCH (c:Character {id: $c}) RETURN c.roles", {"c": kc})
            if not krow or "Heir" not in [str(r) for r in (krow[0][0] or [])]:
                continue
            first = _rows(conn, "MATCH (k:Character {id: $k})-[r:HEIR_TO]->(t:TitleNode) "
                                "WHERE r.line_of_succession = 1 RETURN t.id ORDER BY t.id",
                          {"k": kc})
            if first:
                continue
            conn.execute("MATCH (c:Character {id: $c}) SET c.roles = $r",
                         {"c": kc, "r": [r for r in krow[0][0] if str(r) != "Heir"]})
    except Exception as exc:
        print(f"[risings] deposed man's heir labels skipped: {exc}")
    try:
        if not _holdings_of(conn, ruler):
            rrow = _rows(conn, "MATCH (c:Character {id: $c}) RETURN c.roles", {"c": ruler})
            roles = [str(r) for r in ((rrow[0][0] if rrow else None) or [])]
            if roles and "Player" not in roles and any(r in _RULER_ROLES for r in roles):
                conn.execute("MATCH (c:Character {id: $c}) SET c.roles = $r", {"c": ruler, "r": [r for r in roles if r not in _RULER_ROLES]})
    except Exception as exc:
        print(f"[risings] deposed ruler roles cleanup skipped: {exc}")


# ---------------------------------------------------------------------------
# The news (a player lives in this world)
# ---------------------------------------------------------------------------

def _in_player_realm(conn, pid, tid):
    """True when the player's realm top is the deposed ruler's realm top."""
    if not pid:
        return False
    from db import lieges
    ptop = lieges.top_title(conn, pid)
    if not ptop:
        return False
    return lieges.realm_top_title(conn, ptop) == lieges.realm_top_title(conn, tid)


def _name_of(conn, nid, label="Character", default="A lord"):
    row = _rows(conn, f"MATCH (x:{label} {{id: $i}}) RETURN x.name", {"i": nid}) if nid else []
    return str(row[0][0] or default) if row else str(default)


def _tell_realm(conn, state, ruler, top, rholdings, contender, _unused, _deposed, pid):
    """A crushed rising: a tiding for the player's realm only."""
    try:
        if not _in_player_realm(conn, pid, top[0]):
            return
        from db import finance_sweep as fsw
        fsw.push_tiding(state, f"Men of {top[2]} rose behind {_name_of(conn, contender)} "
                               f"against {rholdings['name'] or 'their lord'}, and were "
                               f"crushed.")
    except Exception as exc:
        print(f"[risings] tiding skipped: {exc}")


def _tell(conn, state, ruler, rholdings, winner, top, direct, in_realm, pid, d_ord):
    """A deposed ruler: a tiding for the player's realm, and a LETTER when he was
    the player's direct liege or direct vassal (the tidings keep six lines)."""
    try:
        from db import finance_sweep as fsw
        old, new = rholdings["name"] or "their lord", _name_of(conn, winner)
        line = (f"In their poverty the men of {top[2]} rose: {old} is put down and "
                f"{new} holds the seat.")
        if in_realm or direct:
            fsw.push_tiding(state, line)
        if direct and pid:
            from db import post_engine, word
            seat = word.seat_of(conn, pid)
            sender = (word.steward_of(conn, seat) if seat else None) or winner
            lid = post_engine.create_letter(conn, sender, pid, line, intent="news",
                                            signed=True, origin="instrument")
            if lid:
                letter = post_engine.load_letter(conn, lid)
                if letter is not None:
                    letter["narration"] = True
                    post_engine.save_letter(conn, {**letter, "id": lid})
            log_event(state, d_ord, "letter", to=pid, ruler=ruler, winner=winner,
                      sent=bool(lid))
    except Exception as exc:
        print(f"[risings] news skipped: {exc}")


# --- Player-title risings (OI-2281), diplomacy instrument (§6.2) & liege bankruptcy ---
def _today_ord(conn, d_ord=None):
    row = _rows(conn, "MATCH (g:GameState) RETURN g.current_date")
    gd = row[0][0] if row and row[0] else None
    g_ord = (gd.date() if hasattr(gd, "date") else gd).toordinal() if gd else int(d_ord or 0)
    return max(int(d_ord), g_ord) if d_ord is not None else g_ord
def _fresh_enough(conn, d_ord):
    from db import finance_model as fm
    return _today_ord(conn, d_ord) - int(d_ord) <= fm.STEWARD_LETTER_MAX_AGE_D
def _load_wars_top(conn, box):
    if box[0] is None:
        try:
            from db import war_engine; box[0] = war_engine._tops_at_war(war_engine.active_wars(conn))
        except Exception as exc: print(f"[risings] wars unread: {exc}")
    return box[0]
def _player_debt_status(state, tid, pid):
    from db import npc_debt
    arr, owed, est = int((state.get("arrears") or {}).get(tid, 0) or 0), npc_debt.arrears_owed(state, pid), int((state.get("expenses_est") or {}).get(tid, 0) or 0)
    if arr >= 3 or state.get("gage") or (owed > 0 and owed >= npc_debt.bankrupt_line(max(est, 100))): return npc_debt.BANKRUPT
    return npc_debt.INDEBTED if (arr >= 1 or owed > 0 or state.get("loan_missed")) else npc_debt.SOLVENT
def _player_officer(conn, pid, seats=("steward", "marshal", "chancellor")):
    try:
        from db import officer_missions as om, word
        cid = next((c for s in seats for c in [om.seat_holder(conn, pid, s)] if c and c != pid), "") or (word.steward_of(conn, word.seat_of(conn, pid)) or "")
        return cid if cid and cid != pid else ""
    except Exception: return ""
def _send_sealed(conn, kind, sender, recipient, schedule, d_ord):
    try:
        from db import instrument_cover
        if sender and recipient and sender != recipient and _fresh_enough(conn, d_ord):
            return instrument_cover.mint_sealed(conn, kind, sender, recipient, schedule, intent="news")
    except Exception as exc: print(f"[risings] sealed letter ({kind}) skipped: {exc}")
    return None
def register_kinds():
    """Spec §6.2: register 'rising_demand' diplomacy instrument (Letters, Matters & parley share one door)."""
    from db import diplomacy as dp
    def _arr(conn, inst, day):
        if not inst.get("in_person"):
            cur = active_player_rising(conn)
            if not cur or cur["id"] != (inst.get("payload") or {}).get("rising_id"): inst["state"] = "void"
        return []
    def _ans(inst):
        out = [{"id": "crush_rising", "label": "Crush the rising"}, {"id": "concede_rising", "label": "Grant concessions"}]
        return out + ([{"id": "yield_crown", "label": "Yield the seat"}] if (inst.get("payload") or {}).get("kind") == "claimant" else [])
    def _on(conn, inst, choice, day):
        res = answer_player_rising(conn, dp.player_id(conn), choice, d_ord=int(day), _from_diplo=True)
        if not res.get("ok"):
            return [{"refused": True, "line": res.get("msg") or "Cannot answer."}]
        d = {"line": res["msg"]}
        if res.get("succession") is not None: d["succession"] = res["succession"]
        if res.get("game_over") is not None: d["game_over"] = res["game_over"]
        return [d]
    dp.register_kind("rising_demand", arrive=_arr, answers=_ans, on_answer=_on, narrate=lambda c, i: str((i.get("payload") or {}).get("summary") or ""))
def _seal_rising_demand(conn, sender, pid, rec, summary, d_ord):
    try:
        from db import diplomacy as dp, post_engine as pe
        if not sender or sender == pid or not _fresh_enough(conn, d_ord): return ""
        register_kinds()
        same_keep = bool(pe.place_of_char(conn, sender) and pe.place_of_char(conn, sender) == pe.place_of_char(conn, pid))
        inst = dp.send(conn, "rising_demand", sender, pid, {"rising_id": rec["id"], "kind": rec["kind"], "title_id": rec["title_id"], "claimant_id": rec.get("claimant_id") or "", "summary": summary}, int(d_ord), to_title=rec["title_id"], immediate=same_keep)
        rec["inst_id"] = str(inst.get("id") or ""); dp.after_commit(conn, inst.get("letters") or []); return rec["inst_id"]
    except Exception as exc: print(f"[risings] rising_demand instrument skipped: {exc}"); return ""
def _check_liege_bankruptcy(conn, state, pid, lieges_map, tops, d_ord, marks):
    lcid = lieges_map.get(pid) if pid else None
    if not lcid or lcid not in tops: return
    from db import finance_sweep as fsw, npc_debt
    ltop, lrec = tops[lcid][0], npc_debt.rec_of(state, tops[lcid][0])
    if not lrec or lrec.get("status") != npc_debt.BANKRUPT: return
    bkey, told = f"{ltop}|{int(lrec.get('bk_since') or 0)}", marks.setdefault("bk_told", {})
    if told.get(ltop) == bkey: return
    told[ltop] = bkey
    line = f"Word has reached the hall that {_name_of(conn, lcid)}, holder of {tops[lcid][2]}, has fallen into receivership and cannot pay his household."
    fsw.push_tiding(state, line); _send_sealed(conn, "liege_bankrupt", _player_officer(conn, pid, ("steward", "chancellor", "marshal")) or lcid, pid, line, d_ord)
    log_event(state, d_ord, "liege_bankrupt", to=pid, liege=lcid, tid=ltop)
def _wartime_rising_allowed(conn, state, tid, realm_top):
    """Wartime exception: allow claimant/independence/depose risings when missed>=2 or warscore<=-25."""
    try:
        from db import manpower as _mp_r
        if any(_mp_r.missed_wage_months(conn, t, fin_state=state) >= 2 for t in {tid, realm_top} if t):
            return True
    except Exception: pass
    try:
        from db import war_engine as _we_r
        tops = {t for t in (tid, realm_top) if t}
        for w in _we_r.active_wars(conn):
            if w.get("status") not in ("herald", "raging"): continue
            sc = int(w.get("score") or 0)
            if (tops & set(_we_r.side_tops(w, "attacker")) and sc <= -25) or (tops & set(_we_r.side_tops(w, "defender")) and -sc <= -25):
                return True
    except Exception: pass
    return False


def _declare_rising_war(conn, winner, pid, ctid, ckind, d_ord, realm_top):
    try:
        from db import lieges, war_engine as we
        we.ensure_schema(conn)
        atk, dfd = _top_tid(_holdings_of(conn, winner)), _top_tid(_holdings_of(conn, pid))
        wars_now = we.active_wars(conn) if atk and dfd else []
        busy = we._tops_at_war(wars_now) if atk and dfd else ()
        dfd_ok = dfd not in busy or we._vulnerable_for_second_front(conn, dfd, wars=wars_now)
        if not atk or not dfd or atk == dfd or atk in busy or not dfd_ok: return ""
        return we._declare_war(conn, we.WarContext(conn, int(d_ord)), "cb_succession" if ckind == "succession" else "cb_claim", atk, dfd, {"goal_title": ctid, "claimant_cid": winner}, int(d_ord), [], private=bool(lieges.realm_top_title(conn, atk) == realm_top)) or ""
    except Exception as exc: print(f"[risings] rising war skipped: {exc}"); return ""
def _player_month_rising(conn, state, d_ord, pid, rholdings, top, rec, cons, holdings, lieges_map, book, realm_top, marks, wars_box, out):
    from db import finance_sweep as fsw
    tid, _tier, tname, _law = top
    if float(rec["v"]) >= RISE_AT and int(rec.get("above") or 0) >= 1 and not state.get(PLAYER_RISING_KEY):
        wm = marks.setdefault("warn", {})
        if d_ord - int(wm.get(pid, -10 ** 9)) >= 180:
            wm[pid] = d_ord
            msg = f"Discontent runs high across {tname}{f' and talk gathers round {_name_of(conn, cons[0][0])}' if cons else ''}; the shire nears an open rising."
            fsw.push_tiding(state, msg); _send_sealed(conn, "rising_warning", _player_officer(conn, pid), pid, msg, d_ord)
    if state.get(PLAYER_RISING_KEY) or int(rec.get("above") or 0) < RISE_MONTHS or d_ord - int(marks["rise"].get(pid, -10 ** 9)) < RISE_EVERY_DAYS: return
    wars_top = _load_wars_top(conn, wars_box)
    if wars_top is None: return
    if (tid in wars_top or realm_top in wars_top) and not (cons and _wartime_rising_allowed(conn, state, tid, realm_top)): return
    p, span = rise_p(rec["v"], rec.get("dread") or 0.0), RISING_DEADLINE_MIN + int(h01(f"rising_due|{pid}|{d_ord}") * (RISING_DEADLINE_MAX - RISING_DEADLINE_MIN + 1))
    unrest, fly = state.get("unrest") or {}, state.get("flight_until") or {}
    hot_c = ([] if cons else sorted((-int(unrest.get(ct, 0) or 0), ct, cn, (book.get(ct) or (None, {}))[0] or "") for ct, tr, cn, _l in rholdings["titles"]
                                    if tr == "Count" and (int(unrest.get(ct, 0) or 0) >= POPULAR_UNREST_AT or int(fly.get((book.get(ct) or (None, {}))[0] or "", 0) or 0) > d_ord)))
    if not cons and not hot_c: return
    marks["rise"][pid] = d_ord
    if h01(f"rising|{pid}|{d_ord}") >= p: return
    if cons:
        winner, ctid, ckind = cons[0]
        if (holdings.get(winner) or {}).get("titles"):
            wid = _declare_rising_war(conn, winner, pid, ctid, ckind, d_ord, realm_top)
            if wid:
                log_event(state, d_ord, "rising_war", ruler=pid, contender=winner, tid=ctid, war_id=wid)
                fsw.push_tiding(state, f"{_name_of(conn, winner)} has raised banners to claim {_name_of(conn, ctid, 'TitleNode', ctid)}.")
                out["risings"].append({"ruler": pid, "contender": winner, "tid": ctid, "war_id": wid}); return
        kind, lid, sender, ctname, wname = "claimant", (book.get(ctid) or (None, {}))[0] or "", winner, _name_of(conn, ctid, "TitleNode", ctid), _name_of(conn, winner)
        u_val = max((int(unrest.get(t[0], 0)) for t in rholdings["titles"] if t[1] == "Count"), default=0)
        sched = f"Men of {ctname} have risen behind {wname} and demand you yield the seat within {span} days."
    else:
        neg_u, ctid, ctname, lid = hot_c[0]
        kind, winner, wname, u_val, sender = "popular", "", "", -neg_u, _player_officer(conn, pid)
        sched = f"The folk of {_name_of(conn, lid, 'LocationNode', ctname)} have risen in open revolt against the dues."
    pr = {"id": f"{'rising' if kind == 'claimant' else 'popular'}_{ctid}_{d_ord}", "kind": kind, "title_id": ctid, "title_name": ctname, "county_id": lid,
          "county_name": _name_of(conn, lid, "LocationNode", ctname if kind == "popular" else ""), "claimant_id": winner, "claimant_name": wname,
          "opened_day": int(d_ord), "deadline_day": int(d_ord) + span, "pressure": int(round(float(rec["v"]))), "unrest": int(u_val), "stakes_all": kind == "claimant" and ctid == tid}
    state[PLAYER_RISING_KEY] = pr; fsw.push_tiding(state, sched)
    if kind == "claimant": _seal_rising_demand(conn, sender, pid, pr, sched, d_ord)
    else: _send_sealed(conn, "rising_warning", sender, pid, sched, d_ord)
    log_event(state, d_ord, "player_rising", kind_rising=kind, ruler=pid, contender=winner, tid=ctid)
    out["risings"].append({"ruler": pid, "contender": winner, "tid": ctid, "kind": kind, "crisis": True})
def player_pressure_info(conn, state=None) -> dict:
    """Contract A: read-only snapshot of player rising pressure and direct liege bankruptcy."""
    from db import finance_engine as fe, lieges, npc_debt
    st, pid = (state if state is not None else fe._load_state(conn)), lieges.player_id(conn)
    ptop, lcid = (lieges.top_title(conn, pid) if pid else ""), (lieges.lieges_of(conn).get(pid) if pid else "")
    ltop = lieges.top_title(conn, lcid) if lcid else ""
    return {"pressure": int(round(float(((st.get(STATE_KEY) or {}).get(ptop) or {}).get("v") or 0.0))) if ptop else 0, "top_tid": str(ptop or ""),
            "top_name": _name_of(conn, ptop, "TitleNode", ptop) if ptop else "", "liege_bankrupt": bool(ltop and npc_debt.status_of(st, ltop) == npc_debt.BANKRUPT),
            "liege_name": _name_of(conn, lcid) if lcid else "", "liege_tid": str(ltop or "")}
def active_player_rising(conn) -> dict | None:
    """Contract A: active claimant or popular rising crisis against the player, or None."""
    from db import finance_engine as fe, lieges
    rec = (fe._load_state(conn) or {}).get(PLAYER_RISING_KEY)
    pid = lieges.player_id(conn) if isinstance(rec, dict) and rec.get("id") else None
    if not pid or rec.get("title_id") not in {t[0] for t in _holdings_of(conn, pid)}: return None
    kind, cl = str(rec.get("kind") or "claimant"), str(rec.get("claimant_id") or "")
    if kind == "claimant":
        alive = _rows(conn, "MATCH (c:Character {id: $c}) WHERE coalesce(c.is_dead, false) = false RETURN c.name", {"c": cl})
        if not alive: return None
        cname, verbs, summary = str(alive[0][0] or rec.get("claimant_name") or "A claimant"), ["crush_rising", "concede_rising", "yield_crown"], f"Men of {rec.get('title_name') or 'your lands'} have risen behind {alive[0][0] or 'a claimant'}."
    else: cname, verbs, summary = "", ["crush_rising", "concede_rising"], f"The folk of {rec.get('county_name') or rec.get('title_name') or 'the county'} stand in open revolt."
    return {"id": str(rec["id"]), "kind": kind, "title_id": str(rec.get("title_id") or ""), "title_name": str(rec.get("title_name") or _name_of(conn, rec.get("title_id"), "TitleNode", rec.get("title_id"))),
            "county_id": str(rec.get("county_id") or ""), "county_name": str(rec.get("county_name") or _name_of(conn, rec.get("county_id"), "LocationNode", "")),
            "claimant_id": cl, "claimant_name": cname, "opened_day": int(rec.get("opened_day") or 0), "deadline_day": int(rec.get("deadline_day") or 0),
            "pressure": int(rec.get("pressure") or 0), "unrest": int(rec.get("unrest") or 0), "summary": summary, "verbs": verbs}
def _ravage_popular(conn, state, rec, day):
    ctid, lid = str(rec.get("title_id") or ""), str(rec.get("county_id") or "")
    if lid:
        state.setdefault("flight_until", {})[lid] = max(int((state.get("flight_until") or {}).get(lid, 0) or 0), int(day) + 180)
        try:
            from db import econ as _econ; est = _econ.load(conn); barn = ((est.get("counties") or {}).get(lid) or {}).get("barn")
            if isinstance(barn, dict):
                barn.update({g: round(q * 0.75, 2) for g, q in barn.items() if isinstance(q, (int, float)) and q > 0}); _econ.save(conn, est)
        except Exception: pass
    state.setdefault("tax", {})[ctid] = "light"; state.setdefault("unrest", {})[ctid] = min(65, int((state.get("unrest") or {}).get(ctid, 65)))
    for prec in (state.get(STATE_KEY) or {}).values():
        if isinstance(prec, dict): prec["v"], prec["above"] = max(float(RISE_RESET), float(prec.get("v") or 0) - 15.0), 0
    log_event(state, day, "popular_ravaged", tid=ctid, county=lid)
def _house_of(conn, cid, landed):
    from db import houses
    r = _rows(conn, "MATCH (c:Character {id: $c}) RETURN c.name, coalesce(c.dynasty, ''), coalesce(c.is_noble, false)", {"c": cid})
    return (r[0][0] or "", houses.house_of_row(r[0][1] or "", r[0][0] or "", bool(r[0][2]), landed)) if r else ("", "")
def _enact_player_loss(conn, state, pid, rec, day):
    from db import heir, titles as titles_m
    cl = str(rec.get("claimant_id") or "")
    held = sorted(((r[0], r[1], r[2], "") for r in titles_m._held(conn, pid)), key=lambda r: (_TIER_RANK.get(r[1], 0), r[0]))
    ids = [h[0] for h in held] if rec.get("stakes_all") else [str(rec["title_id"])]
    t_names, old_prim, old_fort = [h[2] for h in held if h[0] in ids and h[2]], titles_m.primary_seat(conn, pid)[0], _seat_fort_of(conn, held[-1][0])
    p_name, old_house = _house_of(conn, pid, True)
    allow_cl = bool(old_house and _house_of(conn, cl, bool(_holdings_of(conn, cl)))[1] == old_house)
    holdings = _holdings(conn); descs = _transfer_titles_tx(conn, ids, cl, day, state=state, ruler=pid, top_tid=ids[0], unplace=True)
    if descs is None: return None, None, False
    _post_transfer(conn, state, pid, cl, descs); new_top = _top_tid(_holdings_of(conn, cl), ids[0]); _move_into_seat(conn, cl, new_top)
    pres, rem = state.setdefault(STATE_KEY, {}), _holdings_of(conn, pid)
    if held[-1][0] != new_top and not rem: pres.pop(held[-1][0], None)
    pres[new_top] = {"v": float(RISE_RESET), "m": state.get(STAMP_KEY) or "", "above": 0, "u3": {}, "fam": [], "dread": 0.0}
    log_event(state, day, "rising", ruler=pid, winner=cl, tid=ids[0], titles=ids, new_top=new_top)
    dep = heir.on_player_deposed(conn, pid, p_name, old_house, {"cid": cl}, int(day), title_names=t_names, allow_claimant=allow_cl) if not rem else {}
    _tidy_after(conn, pid, cl, held, holdings); moved = False
    if not rem: _relocate_deposed(conn, state, pid, old_fort, int(day), usurper=cl)
    elif old_prim and old_prim in ids: moved = relocate_player_seat(conn, pid, _top_tid(rem), int(day))
    return dep.get("succession"), dep.get("game_over"), moved
def _close_rising(conn, st, rec, outcome, msg, *, _from_diplo=False, succ=None, go=None, moved=False):
    from db import diplomacy as dp, finance_engine as fe
    st.pop(PLAYER_RISING_KEY, None); fe._save_state(conn, st)
    if not _from_diplo and (rec or {}).get("inst_id"):
        try: dp.void(conn, str(rec["inst_id"]), why=outcome)
        except Exception: pass
    return {"ok": True, "msg": msg, "outcome": outcome, "succession": succ, "game_over": go, "moved": moved}
def answer_player_rising(conn, pid: str, verb: str, d_ord: int | None = None, *, _from_diplo: bool = False) -> dict:
    """Contract A: resolve an active rising crisis on the player's realm."""
    from db import drama_engine, finance_engine as fe, lieges, officer_missions as om, purse
    st, cur = fe._load_state(conn), active_player_rising(conn); rec = st.get(PLAYER_RISING_KEY)
    if not rec or not cur or pid != lieges.player_id(conn) or verb not in cur["verbs"]:
        return {"ok": False, "msg": "That choice does not stand for this rising.", "outcome": "", "succession": None, "game_over": None, "moved": False}
    day, held = (int(d_ord) if d_ord is not None else _today_ord(conn)), _holdings_of(conn, pid)
    top_tid = _top_tid(held); prec, unr = (st.get(STATE_KEY) or {}).get(top_tid), st.setdefault("unrest", {})
    if verb == "yield_crown":
        s, g, m = _enact_player_loss(conn, st, pid, rec, day)
        return _close_rising(conn, st, rec, "yielded", f"You yield {cur['title_name']} to {cur['claimant_name']}.", _from_diplo=_from_diplo, succ=s, go=g, moved=m)
    if verb == "concede_rising":
        st.setdefault("tax", {})[cur["title_id"]] = "light"; st.setdefault("policy", {}).setdefault(top_tid, {})["alms"] = "open"
        chest = int((_rows(conn, "MATCH (t:TitleNode {id: $t}) RETURN coalesce(t.gold, 0)", {"t": top_tid}) or [[0]])[0][0] or 0)
        dst = (purse.CHAR, cur["claimant_id"]) if (cur["kind"] == "claimant" and cur["claimant_id"]) else ((purse.FOLK, cur["county_id"]) if cur["county_id"] else None)
        if chest > 0 and dst: purse.transfer(conn, (purse.TITLE, top_tid), dst, min(chest, max(240, chest // 5)), why="rising_concession", partial=True)
        if cur["kind"] == "popular":
            unr[cur["title_id"]] = max(0, int(unr.get(cur["title_id"], 0)) - POPULAR_CONCEDE_UNREST)
            if cur["county_id"]: st.setdefault("flight_until", {})[cur["county_id"]] = max(int((st.get("flight_until") or {}).get(cur["county_id"], 0) or 0), day + 90)
        else:
            unr.update({t: max(0, int(unr.get(t, 0)) - 15) for t, tier in held if tier == "Count"})
        if isinstance(prec, dict): prec["v"], prec["above"] = max(25.0, float(prec.get("v") or RISE_RESET) - POPULAR_CONCEDE_PRESSURE), 0
        log_event(st, day, "conceded", ruler=pid, tid=cur["title_id"], kind_rising=cur["kind"])
        return _close_rising(conn, st, rec, "conceded", "You ease the dues and buy peace across the shire.", _from_diplo=_from_diplo)
    mil = sum(int(r[0] or 0) for r in _rows(conn, "MATCH (:Character {id: $p})-[:HOLDS_TITLE]->(t:TitleNode) RETURN coalesce(t.military_strength, 0)", {"p": pid}))
    mar_c, dread = om.seat_holder(conn, pid, "marshal"), float((prec or {}).get("dread") or 0.0)
    win_p = _clamp(0.50 + ((mil + (int(om._skill(conn, mar_c, "martial")) if mar_c else 5) * 3 + dread / 4.0 + 15.0) - (cur["pressure"] * 1.1 + cur["unrest"] * 0.6 + (35.0 if cur["kind"] == "claimant" else 20.0))) / 140.0, 0.15, 0.90)
    if h01(f"player_crush|{cur['id']}|{day}") < win_p:
        if cur["kind"] == "claimant":
            conn.execute("MATCH (:Character {id: $c})-[cl:CLAIM_ON]->(t:TitleNode) WHERE t.id IN $ts DELETE cl", {"c": cur["claimant_id"], "ts": [t for t, _ in held]})
            unr.update({t: max(0, int(unr.get(t, 0)) - CRUSH_UNREST) for t, tier in held if tier == "Count"})
            try: drama_engine._ensure_flag_edge(conn, pid, cur["claimant_id"], "IS_RIVAL")
            except Exception: pass
        else:
            unr[cur["title_id"]] = max(0, int(unr.get(cur["title_id"], 0)) - POPULAR_CRUSH_UNREST)
            if cur["county_id"]: (st.get("flight_until") or {}).pop(cur["county_id"], None)
        for v in (v for v, l in lieges.lieges_of(conn).items() if l == pid and v != pid):
            try: drama_engine._bump_edge(conn, v, pid, "FEAR_OF", CRUSH_FEAR if cur["kind"] == "claimant" else 5)
            except Exception: pass
        if isinstance(prec, dict): prec["v"], prec["above"] = float(RISE_RESET), 0
        log_event(st, day, "crushed" if cur["kind"] == "claimant" else "popular_crushed", ruler=pid, contender=cur["claimant_id"], tid=cur["title_id"])
        return _close_rising(conn, st, rec, "crushed", "Your banners scatter the rising and restore order.", _from_diplo=_from_diplo)
    if cur["kind"] == "claimant":
        s, g, m = _enact_player_loss(conn, st, pid, rec, day)
        return _close_rising(conn, st, rec, "deposed", f"Your men break; {cur['claimant_name']} takes {cur['title_name']}.", _from_diplo=_from_diplo, succ=s, go=g, moved=m)
    _ravage_popular(conn, st, rec, day)
    return _close_rising(conn, st, rec, "popular_ravaged", f"Your men fail to break the mob; {cur['county_name']} is ravaged and pays no render.", _from_diplo=_from_diplo)
def daily_player_rising(conn, d_ord: int) -> dict | None:
    """Contract A: daily deadline lapse & minor-player regent auto-resolution (never yield_crown)."""
    from db import finance_engine as fe, lieges
    st = fe._load_state(conn); rec = st.get(PLAYER_RISING_KEY)
    if not isinstance(rec, dict) or not rec.get("id"): return None
    cur = active_player_rising(conn)
    if cur is None: _close_rising(conn, st, rec, "stale", ""); return None
    pid = lieges.player_id(conn)
    try:
        from db import regency_rule, temperament
        reg = regency_rule.rules(conn, pid)
        if reg and reg.get("regent_cid"):
            t = temperament.values_of(conn, reg["regent_cid"]) or {}
            choice = "crush_rising" if int(t.get("boldness", 0)) + int(t.get("vengefulness", 0)) >= 20 else "concede_rising"
            res = answer_player_rising(conn, pid, choice, d_ord=int(d_ord))
            try: regency_rule.note_initiative(conn, reg["regent_cid"], f"answered the rising in {cur['title_name']} ({choice.replace('_', ' ')})")
            except Exception: pass
            return res
    except Exception as exc: print(f"[risings] regent rising answer skipped: {exc}")
    if int(d_ord) < int(cur["deadline_day"]): return None
    if cur["kind"] == "claimant": return answer_player_rising(conn, pid, "yield_crown", d_ord=int(d_ord))
    _ravage_popular(conn, st, rec, int(d_ord))
    return _close_rising(conn, st, rec, "popular_ravaged", f"Left unanswered, the revolt ravages {cur['county_name']}.")
