"""wages_pay.py - ONE wage split for every ruler's household (scarcity v2.14/v2.15 A + I, phase 3).

THE RULE (user, 2026-10-25): balance comes from who pays whom. Before this module the household
bill left the chest and LEFT THE MAP: no councillor, knight, servant or envoy was paid a penny of
it, and the player's bill and an NPC's were different sums. Now what leaves a chest is exactly
what is paid out:

  1. The NAMED earners come first, each into his own purse, de-duplicated by cid (a soul is paid
     ONCE, at the dearest of his stations): every seated councillor (chancellor and spymaster
     too), the herald, the captain, household staff and knights who live in the seat, envoys
     abroad, and the attendants who serve a noble (serves_cid).
  2. The UNNAMED remainder of the month's household wages goes to the seat county's folk_d: the
     servants who live in the town and the village.
  3. A named earner whose lord pays less than the due is owed ARREARS, remembered in
     finance_state["wage_arrears"], paid back first when money returns, and felt as a small fall
     in his opinion of the payer each month it stands.
  4. REMITTANCES: a low, skilled or garrison servant sends REMIT_SHARE of what he is paid home, to
     the folk_d of the county where his living kin are (more in dearth, moved by temperament).

Rates are where the code already had them (finance_model.WAGE_BY_ROLE / WAGE_BY_RANK,
HERALD_WAGE, diplomacy.ENVOY_STIPEND, finance_military.RETINUE_WAGE); this is a re-plumbing, not a
rebalance, but for the souls the old quota never counted (chancellor, spymaster, pages, handmaids,
a second marshal): they are now billed AND paid.

SLOTS. The old bill is the ROLE_CATALOG quota (n souls of each role, at the role's rate). A named
soul whose role has a free quota slot FILLS it: the bill is unchanged and he is simply no longer
part of the unnamed remainder. A named soul beyond the quota (or in a role the quota never
counted) is billed on top of it. A knight the retinue already pays (the player's roster) who
also fills a quota slot (the captain) takes that slot out of the household bill.

The module reads in bulk (one scan of the characters the rulers employ, a handful of set queries
for the kin of the remitters) and writes nothing itself: it hands back the month's credits for
ONE batched statement the caller adds to its own transaction. Everything is a function of the
graph, the finance state and the month key, so a jump and a day-by-day run pay the same.
"""
import json

from db import finance_model as fm

# A seated councillor's monthly fee: the officer rate (there was no council fee anywhere in the
# code before this; the quota billed the steward, marshal, chamberlain and chaplain at it).
COUNCIL_FEE = fm.WAGE_BY_RANK["officer"]
# The share of a servant's wage sent home to the village where his kin live (scarcity v2.14/I).
REMIT_SHARE = 0.25
# ... and when the home county is in dearth or famine: kin there are hungry (scarcity v2.15 I).
REMIT_DEARTH_SHARE = 0.50
# How far temperament moves the share: (compassion - greed) / 100 * this, i.e. +-0.10 at the
# extremes - a tender-hearted soul sends more, a grasping one less. Not a cap, a disposition.
REMIT_TEMPER = 0.10
REMIT_MIN, REMIT_MAX = 0.05, 0.75
# Ranks whose wage is sent home (the household role tiers of ROLE_CATALOG).
REMIT_RANKS = ("low", "skilled", "garrison")
# Opinion of the payer lost, per month, by a soul who is owed back wages ("small per month").
ARREARS_OPINION = 1
# Consecutive months of back wages and opinion threshold at/below which an unpaid earner quits (M1a).
ARREARS_QUIT_MONTHS = 3
ARREARS_QUIT_OPINION = -20
# Wages owed to a soul no longer in the lord's pay are forgiven after this many months unrenewed.
ARREARS_FORGET_MONTHS = 24

_COUNCIL_QUOTA_KEYS = ("steward", "marshal", "chaplain", "guard_sergeant")

# What a ruler's station is called in the household view.
KIND_COUNCIL, KIND_HERALD, KIND_KNIGHT, KIND_ENVOY = "council", "herald", "knight", "envoy"
KIND_ATTENDANT, KIND_STAFF = "attendant", "staff"
# The keeper of a lord's other castle (scarcity v2.17, db/castellans.py), paid at the officer rate.
KIND_CASTELLAN = "castellan"
CASTELLAN_WAGE = fm.WAGE_BY_RANK["officer"]


def _rows(conn, q, p=None):
    res = conn.execute(q, p or {})
    out = []
    while res.has_next():
        out.append(res.get_next())
    return out


def _catalog():
    from db.household_generator import ROLE_CATALOG
    return ROLE_CATALOG


def rate_of(key):
    """The monthly pence the code already paid a role: by role key, else by its rank."""
    spec = _catalog().get(key) or {}
    per = fm.WAGE_BY_ROLE.get(key)
    if per is None:
        per = fm.WAGE_BY_RANK.get(spec.get("rank", "low"), 10)
    return int(per)


def rank_of(key):
    return str((_catalog().get(key) or {}).get("rank") or "")


def _castle_staff(key):
    """Household STAFF at a castle (castellans.is_staff_key): a courtier is a guest there, not paid."""
    from db import castellans
    return castellans.is_staff_key(key)


def title_of(key, roles):
    spec = _catalog().get(key) or {}
    return spec.get("title") or (str(roles[0]) if roles else "")


# ---------------------------------------------------------------------------
# The bulk read
# ---------------------------------------------------------------------------

def read_book(conn, state, econ, specs):
    """One read for every ruler in `specs` -> {holder_cid: plan}.

    Each spec: {"holder", "title", "is_player", "tier_n", "seat" (fort id or ''), "county"
    (the house's county id or ''), "line" ({cid: pence} souls another charge of this month
    already pays - the player's roster and envoys), "knights_billed" (the retinue bills the
    household knights, so the quota carries none), "guard_delta" (watch level, pence a guard),
    "guard_quota", "counties" (every county of the house: the unnamed share's range), "castles"
    ([{"fort", "county", "castellan", "quota" ({role key: n}), "released" (cids let go this month:
    no wage)}], the reduced households of the lord's other castles, scarcity v2.17)}.

    A plan: {"holder", "title", "is_player", "county", "counties", "named" ({cid: entry}), "adjust"
    (pence the household bill gains over the static quota, the castles' unfilled places among it),
    "castles" ([{"fort", "county", "unnamed" (pence of the castle's quota no named soul fills)}]),
    "herald_w", "d_named" (what the household pays its named earners)}. An entry: {"due" (the household owes him), "line" (another charge
    pays him), "adj", "key", "kind", "rank", "role", "name", "origin", "share"}."""
    book = {}
    specs = [s for s in specs if s.get("holder")]
    if not specs:
        return book
    holders = {s["holder"] for s in specs}
    home_of = {}                                  # a seat's home_id -> its holder
    for s in sorted(specs, key=lambda x: x["holder"]):
        if s.get("seat"):
            home_of.setdefault(s["seat"], s["holder"])
    # The reduced households of the lords' other castles (scarcity v2.17): a castle's fort and its
    # structures are homes of that lord too, and `site_of` says which castle a home belongs to ('' = the seat).
    castle_of, site_of = {}, {}
    for s in sorted(specs, key=lambda x: x["holder"]):
        for c_ in s.get("castles") or []:
            castle_of[c_["fort"]] = (s["holder"], c_)
            if home_of.setdefault(c_["fort"], s["holder"]) == s["holder"]:
                site_of[c_["fort"]] = c_["fort"]
    if home_of:
        try:
            for fid, bid in _rows(
                    conn, "MATCH (f:LocationNode)-[:CONTAINS]->(b:LocationNode) "
                          "WHERE f.id IN $f AND b.type = 'Structure' RETURN f.id, b.id ORDER BY f.id, b.id",
                    {"f": sorted(home_of)}):
                if home_of.setdefault(bid, home_of.get(fid)) == home_of.get(fid) and fid in castle_of:
                    site_of.setdefault(bid, fid)
        except Exception as exc:
            print(f"[wages] seat structures unread: {exc}")
    # The herald seated at each court (herald._map is the ONE record of whose is whose).
    herald_of = {}
    try:
        from db import herald as _hd
        hmap = {l: h for l, h in _hd._map(conn).items() if l in holders and h}
        living = _hd._living_with_role(conn, list(hmap.values()))
        herald_of = {l: h for l, h in hmap.items() if h in living}
    except Exception as exc:
        print(f"[wages] heralds unread: {exc}")
    # NPC envoys abroad are paid by the household bill; the player's are a charge of their own
    # (officer_missions' Envoys line) and arrive in spec["line"].
    envoys_of = {}
    try:
        from db import diplomacy as _dp
        dst = _dp.load_state(conn)
        for s in specs:
            if not s.get("is_player"):
                es = _dp.envoys_of(conn, s["holder"], st=dst)
                if es:
                    envoys_of[s["holder"]] = [e["cid"] for e in es if e.get("cid")]
    except Exception as exc:
        print(f"[wages] envoys unread: {exc}")
    xids = set(herald_of.values())
    for lst in envoys_of.values():
        xids.update(lst)
    for s in specs:
        xids.update((s.get("line") or {}).keys())
    castellan_of = {}                             # a castellan's cid -> (his lord, the castle)
    for fort_, (lord_, c_) in sorted(castle_of.items()):
        if c_.get("castellan"):
            castellan_of.setdefault(c_["castellan"], (lord_, c_))
            xids.add(c_["castellan"])
    try:
        from db import knights as _kn
        _kn._ensure_home_col(conn)
    except Exception:
        pass
    rows = _rows(
        conn,
        "MATCH (c:Character) WHERE coalesce(c.is_dead, false) = false AND "
        "(c.home_id IN $homes OR coalesce(c.council_of, '') <> '' "
        " OR coalesce(c.serves_cid, '') <> '' OR c.id IN $x) "
        "RETURN c.id, c.name, c.roles, coalesce(c.home_id, ''), coalesce(c.council_of, ''), "
        "coalesce(c.serves_cid, '') ORDER BY c.id",
        {"homes": sorted(home_of), "x": sorted(xids)})
    from db.household_generator import role_key_of
    # An attendant's serves_cid is the PERSON he attends (the lady of the keep, a child, a household knight,
    # a marshal), seldom a titleholder: his employer is the lord of the keep his charge lives in (review
    # comb b2). One set read for the homes of the charges that are not rulers themselves.
    charge_home = {}
    ch_ids = sorted({r_[5] for r_ in rows if r_[5] and r_[5] not in holders})
    if ch_ids:
        try:
            for ch_, hm_ in _rows(conn, "MATCH (c:Character) WHERE c.id IN $i RETURN c.id, coalesce(c.home_id, '') "
                                        "ORDER BY c.id", {"i": ch_ids}):
                charge_home[ch_] = hm_
        except Exception as exc:
            print(f"[wages] charges' homes unread: {exc}")
    spec_of = {s["holder"]: s for s in specs}
    by_herald = {h: l for l, h in herald_of.items()}
    by_envoy = {}
    for l, lst in envoys_of.items():
        for e in lst:
            by_envoy.setdefault(e, l)
    # cid -> (employer, stations {kind: pence})
    emp = {}

    def _put(cid, employer, kind, due, key, roles, name, site=""):
        e = emp.setdefault(cid, {"employer": employer, "stations": {}, "key": key,
                                 "roles": roles, "name": name, "site": ""})
        if e["employer"] != employer:
            return                      # one employer per soul: the first station found (council first)
        e["stations"][kind] = max(int(due), e["stations"].get(kind, 0))
        if site:
            e["site"] = site            # the castle he serves at ('' = the lord's seat)

    line_owner = {}
    for s_ in specs:
        for c_ in (s_.get("line") or {}):
            line_owner.setdefault(c_, s_["holder"])
    for cid, name, roles, home, council_of, serves in rows:
        roles = [str(r) for r in (roles or [])]
        if "Player" in roles:
            continue
        key = role_key_of(roles)
        if cid in by_herald:
            lord = by_herald[cid]
            if lord != cid:
                _put(cid, lord, KIND_HERALD, fm.HERALD_WAGE, "", roles, name)
            continue
        if council_of in holders and council_of != cid:
            _put(cid, council_of, KIND_COUNCIL, max(COUNCIL_FEE, rate_of(key) if key else 0),
                 key, roles, name)
        attended = False                # he attends someone who is here, or a ruler: paid for that, not as staff
        if serves and serves != cid:
            att_rate = rate_of(key) if key else fm.WAGE_BY_RANK["low"]
            if serves in holders:
                _put(cid, serves, KIND_ATTENDANT, att_rate, key, roles, name)
                attended = True
            else:
                # the attendant of a wife, a child, a knight: his lord is the lord of the keep his charge lives
                # in; at a castle only a charge who lives at THAT castle makes him the charge's man - an
                # attendant whose charge is elsewhere is the castle's staff, counted and let go to its quota
                ch_home = charge_home.get(serves, "")
                ch_lord = home_of.get(ch_home)
                if ch_lord and ch_lord != cid and (
                        not site_of.get(home, "") or site_of.get(ch_home, "") == site_of.get(home, "")):
                    _put(cid, ch_lord, KIND_ATTENDANT, att_rate, key, roles, name, site_of.get(ch_home, ""))
                    attended = True
        if home in home_of and home_of[home] != cid:
            lord = home_of[home]
            site = site_of.get(home, "")
            c_spec = castle_of[site][1] if site else None
            if attended:
                pass                    # paid above, as his charge's attendant
            elif site and (cid in (c_spec.get("released") or ()) or not _castle_staff(key) or council_of):
                pass                    # a castle pays its own STAFF: not one let go, a courtier, or another's councillor
            elif key and not (key == "household_knight" and spec_of[lord].get("knights_billed")):
                _put(cid, lord, KIND_STAFF, rate_of(key), key, roles, name, site)
            elif key:
                _put(cid, lord, KIND_KNIGHT, 0, key, roles, name, site)
        if cid in castellan_of:
            lord, c_spec = castellan_of[cid]
            if lord != cid:
                _put(cid, lord, KIND_CASTELLAN, max(CASTELLAN_WAGE, rate_of(key) if key else 0), key, roles,
                     name, c_spec["fort"])
        if cid in by_envoy and by_envoy[cid] != cid:
            from db import diplomacy as _dp
            _put(cid, by_envoy[cid], KIND_ENVOY, _dp.ENVOY_STIPEND, key, roles, name)
        # a soul paid by another charge of this month (the roster, the envoys' line) with no
        # station of his own here still gets his place in the plan, with his name
        if cid in line_owner and cid not in emp and line_owner[cid] != cid:
            _put(cid, line_owner[cid], KIND_KNIGHT if key == "household_knight" else KIND_ENVOY,
                 0, key, roles, name)
    # the plans
    catalog = _catalog()
    for s in sorted(specs, key=lambda x: x["holder"]):
        holder = s["holder"]
        t_idx = max(1, min(5, int(s.get("tier_n") or 2))) - 1
        mine = {c: e for c, e in emp.items() if e["employer"] == holder}
        for c, pence in (s.get("line") or {}).items():       # a line-paid soul never seen above
            if c not in mine and c != holder:
                mine[c] = {"employer": holder, "stations": {}, "key": "", "roles": [],
                           "name": ""}
        # a quota slot is filled PER SITE: the seat against the tier's catalog counts, each castle against
        # its reduced quota (scarcity v2.17)
        by_key = {}
        for c in sorted(mine):
            k = mine[c]["key"]
            if k and k in catalog and KIND_HERALD not in mine[c]["stations"]                     and not (k == "household_knight" and s.get("knights_billed")):
                by_key.setdefault((mine[c].get("site", ""), k), []).append(c)
        castle_q = {c_["fort"]: c_ for c_ in (s.get("castles") or [])}
        filler = {}
        castle_filler = set()    # filling a castle's place: the seat's quota (the bill's base) never paid him
        for (site, k), cids in sorted(by_key.items()):
            n_k = int(catalog[k]["counts"][t_idx]) if not site else int(
                (castle_q.get(site) or {}).get("quota", {}).get(k, 0))
            for c in cids[:n_k]:
                filler[c] = rate_of(k)
                if site:
                    castle_filler.add(c)
        guards = [c for c in by_key.get(("", "guard"), []) if c in filler]
        # the places of each castle's quota no named soul fills are billed too: their pay is the
        # castle's unnamed share (it reaches that county's folk, wages_pay.split_remainder)
        castles_out, unfilled = [], 0
        for c_ in s.get("castles") or []:
            un = 0
            for k, n in sorted((c_.get("quota") or {}).items()):
                got = len([c for c in by_key.get((c_["fort"], k), []) if c in filler])
                un += max(0, int(n) - got) * rate_of(k)
            unfilled += un
            castles_out.append({"fort": c_["fort"], "county": c_.get("county") or "", "unnamed": int(un)})
        named, adjust, d_named = {}, 0, 0
        for c in sorted(mine):
            e = mine[c]
            st = e["stations"]
            line = int((s.get("line") or {}).get(c, 0))
            hdue = max(st.values()) if st else 0
            kind = (KIND_COUNCIL if KIND_COUNCIL in st else KIND_HERALD if KIND_HERALD in st
                    else KIND_CASTELLAN if KIND_CASTELLAN in st
                    else KIND_ENVOY if KIND_ENVOY in st else KIND_KNIGHT if line and not hdue
                    else KIND_ATTENDANT if KIND_ATTENDANT in st and KIND_STAFF not in st
                    else KIND_STAFF)
            if e["key"] == "household_knight" and kind in (KIND_STAFF, KIND_ENVOY):
                kind = KIND_KNIGHT
            topup = max(0, hdue - line) if line else hdue
            # only a SEAT place is already in the bill's base (the tier's quota); a castle's filled place is
            # billed whole, as its unfilled places are (OPUS_REVIEW M1, missed by fix1; Argon caught it)
            adj = topup - (0 if c in castle_filler else int(filler.get(c, 0)))
            due = topup
            if (int(s.get("guard_delta") or 0) and c in guards
                    and guards.index(c) < int(s.get("guard_quota") or 0)):
                due = max(0, due + int(s["guard_delta"]))     # the watch level's pay reaches the men on it
            if kind == KIND_HERALD:
                adj = 0                                       # the herald's wage is the bill's own line
            entry = {"due": int(due), "line": line, "adj": int(adj), "key": e["key"] or "",
                     "kind": kind, "rank": rank_of(e["key"]) if e["key"] else "",
                     "role": title_of(e["key"], e["roles"]) if e["key"] else
                             (str(e["roles"][0]) if e["roles"] else ""),
                     "name": e["name"] or "", "origin": "", "share": 0.0}
            if entry["due"] or entry["line"] or entry["adj"]:
                named[c] = entry
                adjust += entry["adj"]
                d_named += entry["due"]
        adjust += unfilled
        tid_s = str(s.get("title") or "")
        if not s.get("is_player") and isinstance(state, dict):
            rrec = ((state.get("retrenched") or {}).get(tid_s)
                    or (state.get("retrenched") or {}).get(holder))
            if isinstance(rrec, dict) and "council" in (rrec.get("steps") or ()):
                for ck in _COUNCIL_QUOTA_KEYS:
                    if not by_key.get(("", ck)):
                        adjust -= rate_of(ck)
        # a seat built before the cell block keeps NO gaoler (household_generator._gaoler_quota): the
        # static quota's gaoler is not billed there (OPEN_ITEMS L2980). Only while no gaoler is named.
        if s.get("seat") and "gaoler" in catalog and not by_key.get(("", "gaoler")):
            try:
                from db.household_generator import _gaoler_quota
                g_short = int(catalog["gaoler"]["counts"][t_idx]) - int(
                    _gaoler_quota(s["seat"], t_idx + 1, conn))
                if g_short > 0:
                    adjust -= g_short * rate_of("gaoler")
            except Exception as exc:
                print(f"[wages] gaoler quota unread for {s['seat']}: {exc}")
        quota_base = sum(int(spec_c["counts"][t_idx]) * rate_of(k_c) for k_c, spec_c in catalog.items())
        book[holder] = {"holder": holder, "title": tid_s, "is_player": bool(s.get("is_player")),
                        "tier_n": int(t_idx + 1), "quota_base": int(quota_base),
                        "county": s.get("county") or "", "counties": list(s.get("counties") or []),
                        "castles": castles_out, "named": named, "adjust": int(adjust),
                        "herald_w": fm.HERALD_WAGE if holder in herald_of else 0,
                        "d_named": int(d_named)}
    _origins(conn, econ, book)
    return book


def _origins(conn, econ, book):
    """Fill `origin` (a county id) and `share` for the servants who send wages home. A soul with
    no living kin sends nothing; kin of unknown whereabouts means the house's own county."""
    cand = {}
    for plan in book.values():
        for c, e in plan["named"].items():
            if e["rank"] in REMIT_RANKS and e["due"] > 0 and e["kind"] in (KIND_STAFF, KIND_ATTENDANT):
                cand[c] = plan
    if not cand:
        return
    ids = sorted(cand)
    kin = {c: set() for c in ids}
    parents = {c: set() for c in ids}

    def _pairs(q, p):
        try:
            return _rows(conn, q, p)
        except Exception:
            return []

    for a, b in _pairs("MATCH (a:Character)-[:IS_PARENT_OF]->(b:Character) "
                       "WHERE a.id IN $i OR b.id IN $i RETURN a.id, b.id", {"i": ids}):
        if b in kin:
            kin[b].add(a)
            parents[b].add(a)
        if a in kin:
            kin[a].add(b)
    for a, b in _pairs("MATCH (a:Character)-[:IS_CHILD_OF]->(b:Character) "
                       "WHERE a.id IN $i OR b.id IN $i RETURN a.id, b.id", {"i": ids}):
        if a in kin:
            kin[a].add(b)
            parents[a].add(b)
        if b in kin:
            kin[b].add(a)
    for a, b in _pairs("MATCH (a:Character)-[:MARRIED_TO]->(b:Character) "
                       "WHERE a.id IN $i OR b.id IN $i RETURN a.id, b.id", {"i": ids}):
        if a in kin:
            kin[a].add(b)
        if b in kin:
            kin[b].add(a)
    all_parents = sorted({p for s in parents.values() for p in s})
    if all_parents:
        for p, s in _pairs("MATCH (p:Character)-[:IS_PARENT_OF]->(s:Character) "
                           "WHERE p.id IN $p RETURN p.id, s.id", {"p": all_parents}):
            for c in ids:
                if p in parents[c] and s != c:
                    kin[c].add(s)
    every = sorted({k for s in kin.values() for k in s} - set(ids))
    where, home = {}, {}
    if every:
        for k, h in _pairs("MATCH (k:Character) WHERE k.id IN $k AND coalesce(k.is_dead, false) = false "
                           "RETURN k.id, coalesce(k.home_id, '')", {"k": every}):
            home[k] = h
        for k, loc in _pairs("MATCH (k:Character)-[:LOCATED_IN]->(l:LocationNode) "
                             "WHERE k.id IN $k RETURN k.id, l.id ORDER BY k.id, l.id", {"k": sorted(home)}):
            where.setdefault(k, loc)
    locs = sorted({v for v in list(where.values()) + list(home.values()) if v})
    county_of_loc = {}
    if locs:
        for loc, co in _pairs("MATCH (co:LocationNode {type: 'County'})-[:CONTAINS*1..6]->(l:LocationNode) "
                              "WHERE l.id IN $l RETURN l.id, co.id ORDER BY l.id, co.id", {"l": locs}):
            county_of_loc.setdefault(loc, co)
        for loc, in _pairs("MATCH (l:LocationNode {type: 'County'}) WHERE l.id IN $l RETURN l.id", {"l": locs}):
            county_of_loc[loc] = loc
    from db import temperament
    vals = temperament.values_for(conn, ids)
    for c in ids:
        living = sorted(k for k in kin[c] if k in home)
        if not living:
            continue                                   # no living kin: nothing to send to
        tally = {}
        for k in living:
            co = county_of_loc.get(where.get(k, "")) or county_of_loc.get(home.get(k, ""))
            if co:
                tally[co] = tally.get(co, 0) + 1
        plan = cand[c]
        origin = (sorted(tally, key=lambda x: (-tally[x], x))[0] if tally else plan["county"])
        if not origin:
            continue
        v = vals.get(c) or {}
        band = str((((econ or {}).get("counties") or {}).get(origin) or {}).get("band") or "")
        base = REMIT_DEARTH_SHARE if band in ("dearth", "famine") else REMIT_SHARE
        share = base + (int(v.get("compassion", 0)) - int(v.get("greed", 0))) / 100.0 * REMIT_TEMPER
        plan["named"][c]["origin"] = origin
        plan["named"][c]["share"] = round(max(REMIT_MIN, min(REMIT_MAX, share)), 4)


# ---------------------------------------------------------------------------
# The month's settlement
# ---------------------------------------------------------------------------

def new_out():
    """The month's running tally: credits to souls, coin to the folk, opinion falls, the player's
    record."""
    return {"credits": {}, "folk": {}, "opinion": [], "book": {}}


def _record(out, plan, cid, entry, paid, owed, remit):
    if not plan.get("is_player"):
        return
    b = out["book"].setdefault(plan["holder"], {"paid": {}, "remit": {}, "folk_d": 0})
    r = b["paid"].setdefault(cid, {"cid": cid, "name": entry["name"], "role": entry["role"],
                                   "kind": entry["kind"], "due_d": 0, "paid_d": 0, "owed_d": 0,
                                   "remit_d": 0, "county": entry["origin"]})
    r["due_d"] += int(entry["due"] + entry["line"]) if not r["due_d"] else 0
    r["paid_d"] += int(paid)
    r["owed_d"] = int(owed)
    r["remit_d"] += int(remit)
    if remit and entry["origin"]:
        b["remit"][entry["origin"]] = b["remit"].get(entry["origin"], 0) + int(remit)


def _arrears(state):
    a = state.setdefault("wage_arrears", {})
    return a if isinstance(a, dict) else state.setdefault("wage_arrears", {})


def _owe(state, plan, cid, short, mkey):
    a = _arrears(state)
    rec = a.get(cid)
    if not isinstance(rec, dict) or rec.get("by") != plan["holder"]:
        rec = {"by": plan["holder"], "owed": 0, "months": 0}
    rec["owed"] = int(rec.get("owed") or 0) + int(short)
    rec["months"] = int(rec.get("months") or 0) + 1
    rec["last"] = mkey
    a[cid] = rec
    return rec["owed"]


def _credit(out, plan, cid, entry, pay):
    """Put `pay` into cid's purse, less the share he sends home. Returns the remittance."""
    pay = int(pay)
    if pay <= 0:
        return 0
    remit = 0
    if entry.get("origin") and entry.get("share"):
        remit = min(pay, int(pay * float(entry["share"])))
    if remit:
        out["folk"][entry["origin"]] = out["folk"].get(entry["origin"], 0) + remit
    net = pay - remit
    if net:
        out["credits"][cid] = out["credits"].get(cid, 0) + net
    return remit


def _scaled_npc_bill(plan, state, mkey, d_named, cids, wscale=None, table=None):
    """For an NPC household under `wscale < 1` or a `lean` table, return the effective
    household wage bill so paying the scaled/lean bill in full never mints phantom arrears (R5)."""
    if plan.get("is_player") or d_named <= 0 or not cids:
        return None
    tid = str(plan.get("title") or "")
    has_scale = (
        wscale is not None
        or table is not None
        or plan.get("_wscale") is not None
        or (isinstance(state, dict) and tid and (
            tid in (state.get("npc_intake") or {})
            or tid in (state.get("policy") or {})
        ))
    )
    if not has_scale:
        return None
    from db import finance_policy as _fpol
    tb = str(table or (((state.get("policy") or {}).get(tid) or {}).get("table")
                       if isinstance(state, dict) else "") or "customary")
    mult = float(_fpol.TABLE_BOARD_MULT.get(tb, 1.0))
    ws = wscale if wscale is not None else plan.get("_wscale")
    if ws is None and isinstance(state, dict) and tid in (state.get("npc_intake") or {}) and "quota_base" in plan:
        ema = float(state["npc_intake"][tid])
        m_num = int(str(mkey)[5:7])
        q_wages = int(plan["quota_base"]) + int(plan.get("herald_w") or 0) + int(plan.get("adjust") or 0)
        h_w = int(plan.get("herald_w") or 0)
        lights = fm.lighting_cost(int(plan.get("tier_n") or 2), m_num)
        full = max(1, int(q_wages - h_w) + int(lights))
        ws = min(float(fm.HOUSEHOLD_SCALE_MAX), max(float(fm.HOUSEHOLD_SCALE_MIN),
                 float(fm.HOUSEHOLD_INCOME_SHARE) * ema / full))
        base_w = int(round((q_wages - h_w) * ws)) + h_w
        gone = int(((state.get("npc_debt") or {}).get(tid) or {}).get("deserted") or 0)
        bill_w = max(0, int(round(base_w * mult)) - gone * int(fm.DESERTION_WAGE))
    else:
        ws = float(ws) if ws is not None else 1.0
        if "quota_base" in plan and ws != 1.0:
            q_wages = int(plan["quota_base"]) + int(plan.get("herald_w") or 0) + int(plan.get("adjust") or 0)
            h_w = int(plan.get("herald_w") or 0)
            base_w = int(round((q_wages - h_w) * ws)) + h_w
            gone = (int(((state.get("npc_debt") or {}).get(tid) or {}).get("deserted") or 0)
                    if isinstance(state, dict) else 0)
            bill_w = max(0, int(round(base_w * mult)) - gone * int(fm.DESERTION_WAGE))
        else:
            bill_w = int(round(d_named * ws * mult))
    return max(len(cids), int(bill_w))


def process_arrears_quits(conn, state, day=0, holder_filter=None):
    """Named earners owed `ARREARS_QUIT_MONTHS` (3+) months of back wages whose opinion of their
    lord is at or below `ARREARS_QUIT_OPINION` (-20) leave service: unseat if on the council,
    strip household/attendant roles via `household_roles.release_role`, keep arrears owed, and
    call `seekers.leave_service(conn, state, cid, lord_cid, 'unpaid', day)`. Knights are skipped here
    (`finance_military` handles knight desertion at `ARREARS_DESERT`)."""
    if conn is None or not isinstance(state, dict):
        return []
    arrears = state.get("wage_arrears")
    if not isinstance(arrears, dict) or not arrears:
        return []
    cands = []
    for cid, rec in sorted(arrears.items()):
        if not isinstance(rec, dict):
            continue
        if int(rec.get("owed") or 0) <= 0 or int(rec.get("months") or 0) < ARREARS_QUIT_MONTHS:
            continue
        lord_cid = str(rec.get("by") or "")
        if not lord_cid or (holder_filter and lord_cid != str(holder_filter)):
            continue
        cands.append((str(cid), lord_cid))
    if not cands:
        return []
    day = int(day or 0)
    from db import council_engine as _ce
    from db import household_roles as _hr
    from db import officer_missions as _om
    from db import seekers as _sk
    quits = []
    for cid, lord_cid in cands:
        crow = _rows(
            conn,
            "MATCH (c:Character {id: $c}) WHERE coalesce(c.is_dead, false) = false "
            "RETURN c.roles, coalesce(c.council_of, ''), coalesce(c.serves_cid, '')",
            {"c": cid},
        )
        if not crow:
            continue
        roles = [str(r) for r in (crow[0][0] or [])]
        council_of = str(crow[0][1] or "")
        serves_cid = str(crow[0][2] or "")
        if "Player" in roles:
            continue
        if ("Knight" in roles or "Household Knight" in roles) and council_of != lord_cid:
            continue
        prev_seek = (state.get(_sk.STORE_KEY) or {}).get(cid)
        if (isinstance(prev_seek, dict) and str(prev_seek.get("lord") or "") == lord_cid
                and council_of != lord_cid and not serves_cid):
            continue
        op_row = _rows(
            conn,
            "MATCH (a:Character {id: $a})-[o:OPINION_OF]->(b:Character {id: $b}) RETURN o.score",
            {"a": cid, "b": lord_cid},
        )
        op = int(op_row[0][0]) if op_row and op_row[0][0] is not None else 0
        if op > ARREARS_QUIT_OPINION:
            continue
        for seat in _ce.SEATS:
            if _om.seat_holder(conn, lord_cid, seat) == cid:
                _ce.dismiss_officer(conn, lord_cid, seat, cid=cid,
                                    insult=False, grace=False, day=int(day), state=state)
        _hr.release_role(conn, cid)
        _sk.leave_service(conn, state, cid, lord_cid, "unpaid", int(day))
        quits.append(cid)
        _tell_player_quit(conn, cid, lord_cid, int(day))
    return quits


def _tell_player_quit(conn, cid, lord_cid, day):
    """A member of the PLAYER's household quit unpaid: his steward reports it (a word, never a toast)."""
    try:
        from db import life_deeds, word
        pid = life_deeds._player(conn)
        if not pid or lord_cid != pid or not day:
            return
        seat = word.seat_of(conn, pid) or ""
        life_deeds.tell_player(
            conn, "left_service",
            [f"{word.tok(cid)} has left the player's service; the wages owed went unpaid too long."],
            seat, deed_id=life_deeds.left_service_id(cid, lord_cid, day),
            bearer=word.steward_of(conn, seat), scope="household")
    except Exception as exc:
        print(f"[wages] word of the quit skipped: {exc}")


def settle_household(plan, paid, state, mkey, out, wscale=None, table=None):
    """Divide the household wages ACTUALLY paid this month (`paid`) among the named earners and the
    unnamed remainder. Returns the remainder (pence for the seat county's common folk): paid minus
    what reached the named, so debit == credit to the penny.

    Named dues come first; a ruler who paid less than the sum owes the difference as arrears,
    shared out in proportion to each man's due. Back wages are made good first from what is left."""
    paid = max(0, int(paid))
    named = plan["named"]
    cids = [c for c in sorted(named) if named[c]["due"] > 0]
    d_named = sum(named[c]["due"] for c in cids)
    eff_due = {c: named[c]["due"] for c in cids}
    eff_total = d_named
    bill_w = _scaled_npc_bill(plan, state, mkey, d_named, cids, wscale=wscale, table=table)
    if bill_w is not None and bill_w < d_named and d_named > 0:
        eff_due = {}
        left_d = int(bill_w)
        for c in cids:
            eff_due[c] = named[c]["due"] * int(bill_w) // d_named
            left_d -= eff_due[c]
        for c in cids:
            if left_d <= 0:
                break
            if eff_due[c] < named[c]["due"]:
                eff_due[c] += 1
                left_d -= 1
        eff_total = sum(eff_due.values())
    pay = {}
    if eff_total and paid >= eff_total:
        pay = {c: eff_due[c] for c in cids}
    elif eff_total:
        left = paid
        for c in cids:
            pay[c] = eff_due[c] * paid // eff_total
            left -= pay[c]
        for c in cids:                                 # the penny left over goes man by man
            if left <= 0:
                break
            if pay[c] < eff_due[c]:
                pay[c] += 1
                left -= 1
    remain = paid - sum(pay.values())
    arrears = _arrears(state)
    for c in sorted(named):
        e = named[c]
        short = eff_due.get(c, 0) - pay.get(c, 0)
        rec = arrears.get(c)
        if short > 0:
            _owe(state, plan, c, short, mkey)
        elif remain > 0 and isinstance(rec, dict) and rec.get("by") == plan["holder"] and int(rec.get("owed") or 0) > 0:
            back = min(int(rec["owed"]), remain)       # back wages, made good first
            pay[c] = pay.get(c, 0) + back
            remain -= back
            rec["owed"] = int(rec["owed"]) - back
            if rec["owed"] <= 0:
                arrears.pop(c, None)
            else:
                rec["months"] = max(1, int(rec.get("months") or 1) - 1)
                rec["last"] = mkey
    for c in sorted(named):
        e = named[c]
        if c not in pay:
            continue
        remit = _credit(out, plan, c, e, pay[c])
        rec = arrears.get(c)
        owed = int(rec.get("owed") or 0) if isinstance(rec, dict) else 0
        _record(out, plan, c, e, pay[c], owed, remit)
        if owed > 0 and isinstance(rec, dict) and rec.get("by") == plan["holder"]:
            out["opinion"].append((c, plan["holder"], -ARREARS_OPINION))
    if plan.get("is_player"):
        b = out["book"].setdefault(plan["holder"], {"paid": {}, "remit": {}, "folk_d": 0})
        b["folk_d"] = int(b.get("folk_d") or 0) + int(remain)
    return int(remain)


def split_remainder(plan, remain, pop, wscale=1.0):
    """Where the household's UNNAMED share goes (scarcity v2.17): {county: pence}, summing to `remain`.

    Each of the lord's other castles first takes the share of its own reduced quota no named soul
    fills (the servants and men-at-arms who live in that county's villages), scaled by the hall's
    means like the rest of the bill; what is left spreads over ALL the lord's counties by population
    (`pop`: {county: people}), because a castle draws its servants from his villages and the seat's
    servants from his towns. The pennies the shares leave go to the larger counties first, ties by id.
    A house of one county with no castle gives all of it to that county: the rule as it was."""
    remain = max(0, int(remain))
    out = {}
    left = remain
    for c in sorted(plan.get("castles") or [], key=lambda x: x["fort"]):
        if not c.get("county") or left <= 0:
            continue
        share = min(left, int(round(int(c.get("unnamed") or 0) * float(wscale))))
        if share > 0:
            out[c["county"]] = out.get(c["county"], 0) + share
            left -= share
    if left <= 0:
        return out
    weights = {c: max(0, int(pop.get(c, 0))) for c in sorted(set(plan.get("counties") or []) | {plan.get("county") or ""})
               if c}
    if not weights or not sum(weights.values()):
        weights = {c: 1 for c in weights}
    if not weights:
        return out                                   # no county at all: the caller keeps the coin
    total = sum(weights.values())
    given = {c: left * w // total for c, w in weights.items()}
    rest = left - sum(given.values())
    order = sorted(weights, key=lambda c: (-(left * weights[c] % total), -weights[c], c))
    for c in order:
        if rest <= 0:
            break
        given[c] += 1
        rest -= 1
    for c, n in given.items():
        if n > 0:
            out[c] = out.get(c, 0) + n
    return out


def settle_line(plan, payees, pay, state, mkey, out):
    """Divide `pay` pence of a charge that names its payees ({cid: due}: the player's roster of
    knights, the envoys abroad) among them in proportion to their dues. A short payment is
    arrears. Returns the pence left over (payees that no longer exist): the caller sends it to
    the folk. Debit == credit to the penny."""
    pay = max(0, int(pay))
    due = {c: int(d) for c, d in sorted((payees or {}).items()) if int(d) > 0}
    total = sum(due.values())
    if not total:
        return pay
    got = {}
    if pay >= total:
        got = dict(due)
    else:
        left = pay
        for c in due:
            got[c] = due[c] * pay // total
            left -= got[c]
        for c in due:
            if left <= 0:
                break
            if got[c] < due[c]:
                got[c] += 1
                left -= 1
    remain = pay - sum(got.values())
    arrears = _arrears(state)
    for c in due:
        e = plan["named"].get(c) or {"due": 0, "line": due[c], "kind": KIND_KNIGHT, "name": "",
                                     "role": "", "origin": "", "share": 0.0, "rank": ""}
        short = due[c] - got[c]
        if short > 0:
            _owe(state, plan, c, short, mkey)
        else:
            rec = arrears.get(c)
            if remain > 0 and isinstance(rec, dict) and rec.get("by") == plan["holder"] \
                    and int(rec.get("owed") or 0) > 0 and not e.get("due"):
                back = min(int(rec["owed"]), remain)
                got[c] = got.get(c, 0) + back
                remain -= back
                rec["owed"] = int(rec["owed"]) - back
                if rec["owed"] <= 0:
                    arrears.pop(c, None)
                else:
                    rec["months"] = max(1, int(rec.get("months") or 1) - 1)
                    rec["last"] = mkey
        if got[c]:
            out["credits"][c] = out["credits"].get(c, 0) + got[c]
        rec = arrears.get(c)
        owed = int(rec.get("owed") or 0) if isinstance(rec, dict) else 0
        _record(out, plan, c, dict(e, due=0, line=due[c]), got[c], owed, 0)
        if short > 0:
            out["opinion"].append((c, plan["holder"], -ARREARS_OPINION))
    return remain


def add_arrears(state, cid, holder, owed, mkey):
    """Record `owed` pence a lord could not pay `cid` outside the month's account (a dismissed
    knight's last month). The same record the account keeps; made good by the household step."""
    if int(owed) > 0 and cid and holder:
        _owe(state, {"holder": holder}, cid, int(owed), mkey)


def prune(state, book, mkey):
    """Forget wages owed to a soul who has left the pay of a lord for ARREARS_FORGET_MONTHS."""
    a = state.get("wage_arrears")
    if not isinstance(a, dict):
        return
    try:
        y, m = int(mkey[:4]), int(mkey[5:7])
    except Exception:
        return
    now = y * 12 + m
    for c in sorted(a):
        rec = a[c]
        plan = book.get(rec.get("by")) if isinstance(rec, dict) else None
        if not isinstance(rec, dict) or int(rec.get("owed") or 0) <= 0:
            a.pop(c, None)
            continue
        if plan and c in plan["named"]:
            continue
        try:
            ly, lm = int(str(rec.get("last"))[:4]), int(str(rec.get("last"))[5:7])
            if now - (ly * 12 + lm) >= ARREARS_FORGET_MONTHS:
                a.pop(c, None)
        except Exception:
            a.pop(c, None)


def finish(state, out, mkey, player_holder=None):
    """Store the player's record of the month (the household view reads it)."""
    if player_holder:
        b = out["book"].get(player_holder) or {"paid": {}, "remit": {}, "folk_d": 0}
        state["wage_book"] = {"mkey": mkey, "holder": player_holder,
                              "paid": [b["paid"][c] for c in sorted(b["paid"])],
                              "remit": {k: int(v) for k, v in sorted(b["remit"].items())},
                              "folk_d": int(b.get("folk_d") or 0)}


def credit_stmts(out):
    """The month's one batched write: every named soul's purse, in one statement."""
    rows = [{"id": c, "d": int(d)} for c, d in sorted(out["credits"].items()) if int(d) > 0]
    if not rows:
        return []
    return [("UNWIND $rows AS r MATCH (c:Character {id: r.id}) "
             "SET c.gold = coalesce(c.gold, 0) + r.d", {"rows": rows})]


# ---------------------------------------------------------------------------
# The household view (the player's eye)
# ---------------------------------------------------------------------------

def view(conn, state, pid):
    """Who was paid what at the last account, who is owed, and what the servants sent home and to
    which villages. Plain data for the household tab; empty before the first account."""
    wb = state.get("wage_book") if isinstance(state.get("wage_book"), dict) else None
    arrears = state.get("wage_arrears") if isinstance(state.get("wage_arrears"), dict) else {}
    owed = {c: int(r.get("owed") or 0) for c, r in arrears.items()
            if isinstance(r, dict) and r.get("by") == pid and int(r.get("owed") or 0) > 0}
    names = {}
    county_ids = set(((wb or {}).get("remit") or {}).keys())
    for p in (wb or {}).get("paid") or []:
        if p.get("county"):
            county_ids.add(p["county"])
    if county_ids:
        try:
            for cid, nm in _rows(conn, "MATCH (l:LocationNode) WHERE l.id IN $i RETURN l.id, l.name",
                                 {"i": sorted(county_ids)}):
                names[cid] = nm
        except Exception:
            pass
    paid = []
    for p in (wb or {}).get("paid") or []:
        paid.append({
            "cid": p["cid"], "name": p.get("name") or "", "role": p.get("role") or "",
            "kind": p.get("kind") or "", "due_d": int(p.get("due_d") or 0),
            "paid_d": int(p.get("paid_d") or 0), "owed_d": int(owed.get(p["cid"], 0)),
            "sent_home_d": int(p.get("remit_d") or 0),
            "home": names.get(p.get("county"), "") if p.get("remit_d") else "",
            "paid_s": fm.fmt_lsd(int(p.get("paid_d") or 0)),
        })
    remitted = [{"county_id": c, "county": names.get(c, ""), "amount_d": int(d),
                 "amount_s": fm.fmt_lsd(int(d))}
                for c, d in sorted(((wb or {}).get("remit") or {}).items())]
    return {
        "month": (wb or {}).get("mkey") or "",
        "paid": paid,
        "arrears": [{"cid": c, "owed_d": d, "owed_s": fm.fmt_lsd(d)} for c, d in sorted(owed.items())],
        "arrears_total_d": sum(owed.values()),
        "arrears_total_s": fm.fmt_lsd(sum(owed.values())),
        "sent_home": remitted,
        "sent_home_total_d": sum(r["amount_d"] for r in remitted),
        "to_common_folk_d": int((wb or {}).get("folk_d") or 0),
    }
