"""towns_book.py - THE TOWNS BOOK's one read (Living Towns, owner 2026-11-09: "top-level, closely
linked to the other books. Figures are REPORTED and DATED").

The lord is not omniscient: every figure here is what a named head told him on a named day, or what
he saw with his own eyes when he rode there himself. The book is an INDEX over stores that already
exist, never a second store:

  * the places: the Settlement and Village nodes of the lord's SEAT county
    (render_ride.seat_county), the seat town first (render_ride.plan's principal rule);
  * the head of each: the HEADS edge (reeves.py), read in one query, never stamped or healed here;
  * the render: finance state["town_reports"] (written by render_ride.resolve on account day) and
    state["town_seen"] (written by render_ride.record_town_seen when the lord arrives in a town).
    `said_due_d` and everything under state["render_rides"] are internal ride bookkeeping (a crooked
    reeve's skim among it) and never leave this module;
  * the market day: schedule_model._is_market_day, the game's own weekly rule (a place without the
    market charter has none);
  * the liberties: db/town_liberties.py (the charters on the place's own blob), one line each;
  * the fortune: blob["fortune"] as db/town_growth.py stamps it once a month (THRIVING / HOLDING /
    FAILING and its reason keys), on the list and the drill-in alike; absent until stamped.

A head's name crosses only when the lord knows it (name_knowledge.named_set, the dossier's rule; a
face met is not a name told); else the client shows the style alone. READS ONLY: writes nothing.

THE DRILL-INS (`place_view`, GET /api/towns/place/<id>; Towns missing pieces B10, 2026-11-12): one
chosen place of the seat county, read when the lord opens it -
  * its head's CIRCLE: his household (post_engine._head_household) and the town's notables
    (reeves.town_notables), each named only by the rule above, else a stranger's descriptor
    (name_knowledge.stranger_descriptor: 'A baker');
  * its PLACES: the signed buildings of the in-town directory (key Z) - the place's own Structure
    nodes, their shop_names titles - the keeper named only when the lord knows him;
  * its MATTERS: the docket the Matters window shows (matters.cached_docket), those that belong to
    this place (named by it, a case of its court, a petition of one of its folk);
  * its WORKS: finance_works.view for the county - works are per county, ONE at a time - only the
    works of this place's kind (never a castle's), and the seal that may order one through the
    existing POST /api/finance/work/start.
Reads only: the one write a work order makes is that endpoint's.
"""
import datetime
import math

WEEKDAYS = ("Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday")


def _rows(conn, query, params=None):
    res = conn.execute(query, params or {})
    out = []
    while res.has_next():
        out.append(res.get_next())
    return out


def _date_s(d):
    """The Economy book's ledger date (finance_engine.ledger_view's `date_s`)."""
    from db import finance_model as fm
    return f"{d.day} {fm.MONTH_NAMES[d.month - 1]} {d.year}"


def _ord_s(day_ord):
    try:
        return _date_s(datetime.date.fromordinal(int(day_ord)))
    except Exception:
        return ""


def _known_set(conn, pid, cids):
    """The cids among `cids` whose name the lord knows: KNOWS_NAME (name_knowledge.named_set, the
    dossier's rule), and himself. HAS_MET is NOT a name: a face seen is not a name told (a stranger
    in a parley stays "A miller" until somebody says the name - name_knowledge's own header). This
    read once unioned HAS_MET in, and so named a head the lord had met but was never told of (B10,
    2026-11-12): do not put it back."""
    cids = sorted({c for c in cids if c})
    if not pid or not cids:
        return set()
    from db import name_knowledge
    named = name_knowledge.named_set(conn, pid)
    if named is None:                       # the table unreachable: the dossier's fail-open
        return set(cids)
    return {c for c in cids if c in named or c == pid}


def _market(place_id, today):
    from db.schedule_model import _is_market_day
    for k in range(7):
        d = today + datetime.timedelta(days=k)
        if _is_market_day(place_id, d):
            return {"weekday_s": WEEKDAYS[d.weekday()], "next_day_iso": d.isoformat(),
                    "next_date_s": _date_s(d), "today": k == 0}
    return None


def _rest(conn, place_id):
    """The place's weekly day of rest, a custom the lord knows of his own towns: by the place's
    county faith (holy_day.place_faith). None for a secret faith (it keeps its day behind shut
    doors) and for a faith with no weekly day."""
    from db import holy_day
    wd = holy_day.weekly_day(holy_day.place_faith(conn, place_id))
    if not wd or wd["secret"]:
        return None
    return {"weekday_s": WEEKDAYS[wd["weekday"]], "full": wd["rest"] == "full",
            "hour": wd["hour"]}


def _city(conn, sid, kind, pid, today):
    """A city's line (db/city_life.py: its quarters and their guilds, the Cathedral, the day the
    masters sit); None for any other place and on a failed read."""
    if kind != "City":
        return None
    try:
        from db import city_life
        return city_life.book_entry(conn, sid, pid, today)
    except Exception as exc:
        print(f"[towns-book] the city line of {sid} unread: {exc}")
        return None


def _since_note(since, kind):
    """The head's line after his name (the client prints it after a comma): since when, or how he
    came to it (db/reeve_choosing.py writes it on the HEADS edge: kind 'lord' = the lord's own
    pick; a head set on Michaelmas, 29 September, was chosen by the town then)."""
    if kind == "lord":
        return "the lord's choice"
    if since <= 0:
        return ""
    try:
        d = datetime.date.fromordinal(int(since))
    except Exception:
        return ""
    if (d.month, d.day) == (9, 29):
        return f"chosen at Michaelmas {d.year}"
    return f"since {_ord_s(since)}"


def _next_account(today):
    from db import finance_model as fm
    d = today + datetime.timedelta(days=1)
    for _ in range(40):
        if fm.is_account_day(d):
            break
        d += datetime.timedelta(days=1)
    return {"day_iso": d.isoformat(), "date_s": _date_s(d)}


def _liberties(conn, sid, today_ord, year):
    """The place's liberties (db/town_liberties.py), one fixed line each. Never raises."""
    try:
        from db import town_liberties
        return town_liberties.book_lines(conn, sid, today_ord, year)
    except Exception as exc:
        print(f"[towns-book] liberties unread ({sid}): {exc}")
        return []


_FORTUNE_STATES = ("THRIVING", "HOLDING", "FAILING")


def _fortune(blob):
    """The place's FORTUNE as town_growth stamped it once a month (blob["fortune"]: state, reason
    keys, day), or None when it has none yet (an old world, a place before its first month, a v1
    place): the book then shows nothing and never makes one up. Only the three states cross; the
    reason keys cross as town_growth wrote them (strings only; the client words them)."""
    f = blob.get("fortune") if isinstance(blob, dict) else None
    if not isinstance(f, dict) or f.get("state") not in _FORTUNE_STATES:
        return None
    raw = f.get("reasons")
    reasons = [r for r in raw if isinstance(r, str) and r] if isinstance(raw, list) else []
    try:
        day = int(f.get("day") or 0)
    except (TypeError, ValueError):
        day = 0
    return {"state": f["state"], "reasons": reasons, "day": day}


def _character(conn, sid, hidden=None):
    """(character dict | None, fact lines) of one place - the town's dealt character as data
    (towns-m2m6 F4). `town_character.of` deals a town ONCE and stores it on the node, so only a
    place never read before pays the deal; the book lists the seat county's places only, and
    every later open is a stored read. A failure shows no character, never sinks the book."""
    try:
        from db import town_character as tch
        ch = tch.of(conn, sid, hidden=hidden)
        if not ch:
            return None, []
        return ch, tch.facts(conn, sid, hidden=hidden, _ch=ch)
    except Exception as exc:
        print(f"[towns-book] character of {sid} unread: {exc}")
        return None, []


def view(conn, player_id):
    """-> {county: {id, name}, today_s, places: [...], next_account: {day_iso, date_s}}."""
    from db import clergy_gen, econ, finance_engine as fe, finance_model as fm, render_ride, sites
    _today_ord, today = econ.world_date(conn)
    try:
        from db import town_liberties
        town_liberties.ensure_synced(conn)      # _market below asks the charters through _is_market_day
    except Exception:
        pass
    out = {"county": None, "today_s": _date_s(today), "places": [],
           "next_account": _next_account(today)}
    county = render_ride.seat_county(conn, player_id)
    if not county:
        return out
    hidden = sites.hidden_ids(conn, viewer_cid=player_id)
    if county in hidden:
        return out
    crow = _rows(conn, "MATCH (co:LocationNode {id: $id}) RETURN co.name", {"id": county})
    out["county"] = {"id": county, "name": (crow[0][0] if crow else "") or ""}

    rows = [
        r for r in _rows(
            conn,
            "MATCH (co:LocationNode {id: $id})-[:CONTAINS]->(s:LocationNode) "
            "WHERE s.type = 'Settlement' OR s.type = 'Village' "
            "RETURN s.id, s.name, s.type, s.blob ORDER BY s.id",
            {"id": county})
        if r[0] not in hidden
    ]
    if not rows:
        return out
    places = [(r[0], r[1] or "", r[2], clergy_gen._blob(r[3])) for r in rows]
    # render_ride.plan's principal: the town marked seat, else the first town, else the first place
    towns_only = [p for p in places if p[2] == "Settlement"]
    principal = next((p[0] for p in towns_only if p[3].get("seat")), None)
    if principal is None:
        principal = (towns_only or places)[0][0]

    heads = {}
    try:
        # the greatest since_day, then the smallest id (reeves._read_and_heal_head's keep rule)
        for sid, cid, name, since, hkind in _rows(
                conn,
                "MATCH (c:Character)-[h:HEADS]->(l:LocationNode) "
                "WHERE l.id IN $ids AND coalesce(c.is_dead, false) = false "
                "RETURN l.id, c.id, c.name, coalesce(h.since_day, 0), coalesce(h.kind, '') "
                "ORDER BY l.id, coalesce(h.since_day, 0) DESC, c.id",
                {"ids": [p[0] for p in places]}):
            heads.setdefault(sid, (cid, name or "", int(since or 0), str(hkind or "")))
    except Exception as exc:
        print(f"[towns-book] heads unread ({county}): {exc}")

    fstate = fe._load_state(conn)
    reports = fstate.get("town_reports") or {}
    seen_map = fstate.get("town_seen") or {}
    by_cids = [str((reports.get(p[0]) or {}).get("by") or "") for p in places]
    names = {}
    if any(by_cids):
        for cid, name in _rows(conn, "MATCH (c:Character) WHERE c.id IN $ids "
                                     "RETURN c.id, c.name ORDER BY c.id",
                               {"ids": sorted({c for c in by_cids if c})}):
            names[cid] = name or ""
    known = _known_set(conn, player_id, [h[0] for h in heads.values()] + by_cids)

    def _style(stype, name, blob):
        return "Mayor" if stype == "Settlement" and clergy_gen._kind(name, blob) == "City" else "Reeve"

    def _key(p):
        sid, name, stype, _b = p
        return (0 if sid == principal else 1, 0 if stype == "Settlement" else 1, name.lower(), sid)

    # the town's dealt character is the world's (stored on the node, spoken by its souls): anonymous
    hidden_anon = sites.hidden_ids(conn, viewer_cid="")
    for sid, name, stype, blob in sorted(places, key=_key):
        kind = "Village" if stype == "Village" else clergy_gen._kind(name, blob)
        character, character_lines = _character(conn, sid, hidden=hidden_anon)
        style = _style(stype, name, blob)
        head = None
        if sid in heads:
            hcid, hname, since, hkind = heads[sid]
            head = {"cid": hcid, "style": style, "name": hname if hcid in known else "",
                    "since_day": since, "since_s": _since_note(since, hkind),
                    "known": hcid in known}
        rep = reports.get(sid)
        reported_entry = None
        rep_mkey = ""
        if isinstance(rep, dict):
            by = str(rep.get("by") or "")
            prev = rep.get("prev_render_d")
            render_d = int(rep.get("render_d") or 0)
            robbed_d = int(rep.get("robbed_d") or 0)
            r_day = int(rep.get("day") or 0)
            rep_mkey = str(rep.get("mkey") or "")
            reported_entry = {"day": r_day, "date_s": _ord_s(r_day),
                              "by_cid": by, "by_style": style,
                              "by_name": names.get(by, "") if by in known else "",
                              "render_d": render_d, "render_s": fm.fmt_lsd(render_d),
                              "prev_render_d": int(prev) if prev is not None else None,
                              "prev_render_s": fm.fmt_lsd(int(prev)) if prev is not None else None,
                              "robbed_d": robbed_d, "robbed_s": fm.fmt_lsd(robbed_d)}
        sn = seen_map.get(sid)
        seen_entry = None
        seen_mkey = ""
        # A sight is the lord's who made it: his heir's book does not hold the dead man's visit
        # as "your own eyes" (an old entry with no `lord` is kept as it was).
        if isinstance(sn, dict) and sn.get("lord") and sn.get("lord") != player_id:
            sn = None
        if isinstance(sn, dict):
            figs = sn.get("figures") if isinstance(sn.get("figures"), dict) else sn
            s_day = int(sn.get("day") or 0)
            s_date = _ord_s(s_day)
            s_prev = figs.get("prev_render_d")
            s_render_d = int(figs.get("render_d") or 0)
            s_robbed_d = int(figs.get("robbed_d") or 0)
            seen_mkey = str(sn.get("mkey") or "")
            seen_entry = {"day": s_day, "date_s": s_date,
                          "by": "seen",
                          "by_s": f"seen with your own eyes, {s_date}" if s_date else "seen with your own eyes",
                          "by_cid": "", "by_style": "", "by_name": "",
                          "render_d": s_render_d, "render_s": fm.fmt_lsd(s_render_d),
                          "prev_render_d": int(s_prev) if s_prev is not None else None,
                          "prev_render_s": fm.fmt_lsd(int(s_prev)) if s_prev is not None else None,
                          "robbed_d": s_robbed_d, "robbed_s": fm.fmt_lsd(s_robbed_d)}
        if seen_entry is not None and (reported_entry is None or seen_entry["day"] > reported_entry["day"]):
            report = seen_entry
        else:
            report = reported_entry
        # The two are set side by side only when they speak of the SAME month's render (a different
        # harvest, tax or unrest between the lord's visit and the account day is no crooked reeve);
        # a sight with no month on it (an old entry) is not compared.
        both_differ = (
            reported_entry is not None
            and seen_entry is not None
            and bool(seen_mkey) and seen_mkey == rep_mkey
            and (seen_entry["render_d"] + seen_entry["robbed_d"])
            != (reported_entry["render_d"] + reported_entry["robbed_d"])
        )
        out["places"].append({"id": sid, "name": name, "kind": kind, "seat": sid == principal,
                              "head": head, "report": report,
                              "character": character, "character_lines": character_lines,
                              "reported": dict(reported_entry) if both_differ else None,
                              "seen": dict(seen_entry) if both_differ else None,
                              "market": _market(sid, today),
                              "rest": _rest(conn, sid),
                              "city": _city(conn, sid, kind, player_id, today),
                              "liberties": _liberties(conn, sid, _today_ord, today.year),
                              "fortune": _fortune(blob)})
    return out


# ===================================================================================================
# THE DRILL-INS: one place, read when the lord opens it (B10)
# ===================================================================================================

# Which of the county's works belong on WHICH page. Works are the county's (finance_works: one at a
# time per county); the book shows on a town's page the works a town raises and on a village's the
# works of the fields, the woods and the water. A castle's works (its walls, barracks, armoury and
# stables) are the keep's and appear on neither: the Economy and Military books keep them. A work
# that is in neither set below is shown nowhere here - towns_drill_probe D9 fails when the catalogue
# grows a work nobody has placed, so a new one is placed on purpose, never dropped by accident.
TOWN_WORKS = frozenset((
    "market_charter", "muster_yard", "town_walls", "harbour", "cog", "granary", "mill", "ind:mill",
    "ind:bakery", "ind:brewery", "ind:weaver", "ind:smith", "ind:salter",
    # the toll house (WP-TOLL, user 11-29 "Yes!!!"): its site is a crossing; it shows on the page of the
    # town at that crossing's road end (_works' _xing_place), never on a town without a crossing of its own
    "toll_house",
))
VILLAGE_WORKS = frozenset((
    "mine_works", "ind:woodcutter", "ind:shepherds", "ind:fishery", "ind:kiln", "ind:quarry",
    "ind:hunting_lodge", "ind:saltern", "ind:vineyard", "ind:mine",
))
CASTLE_WORKS = frozenset(("walls", "barracks", "armoury", "stables"))

# The reasons a work cannot begin that the land itself gives (no river, no mine, no coast, the
# county's crafts not yet full): such a work is not offered on the page, only counted. The ones
# that can change by the lord's own doing (the coin, the work in hand, the king's licence) are shown.
_LAND_REASONS = frozenset(("no_river", "no_town", "no_mine", "no_fort", "no_site", "no_port",
                           "not_seeded", "not_saturated", "no_crossing", "all_tolled"))

_REL_WORDS = {
    "spouse": ("husband", "wife"), "child": ("son", "daughter"), "parent": ("father", "mother"),
    "sibling": ("brother", "sister"), "grandchild": ("grandson", "granddaughter"),
}


def works_of_kind(kind):
    """The work keys a page of `kind` ('City' | 'Town' | 'Village') shows."""
    return VILLAGE_WORKS if kind == "Village" else TOWN_WORKS


def _place_row(conn, player_id, sid):
    """(county_id, name, stype, blob) when `sid` is a town or village of the lord's seat county,
    else None: the book covers his seat county only (view()'s own rule)."""
    from db import clergy_gen, render_ride
    county = render_ride.seat_county(conn, player_id)
    if not county or not sid:
        return None
    rows = _rows(conn,
                 "MATCH (co:LocationNode {id: $co})-[:CONTAINS]->(s:LocationNode {id: $id}) "
                 "WHERE s.type = 'Settlement' OR s.type = 'Village' "
                 "RETURN s.name, s.type, s.blob",
                 {"co": county, "id": sid})
    if not rows:
        return None
    return county, rows[0][0] or "", rows[0][1], clergy_gen._blob(rows[0][2])


def _people(conn, player_id, cids, today):
    """{cid: {cid, name, known, label, gender}} for the LIVING souls among `cids` (the lord left
    out). `name` is the true name only when the lord knows it (_known_set); `label` is what he may
    call the soul - the name, else what a stranger looks like across the street ('A baker',
    name_knowledge.stranger_descriptor)."""
    from db import name_knowledge, shop_names
    cids = sorted({c for c in cids if c and c != player_id})
    if not cids:
        return {}
    known = _known_set(conn, player_id, cids)
    out = {}
    for cid, name, roles, gender, dob in _rows(
            conn,
            "MATCH (c:Character) WHERE c.id IN $ids AND coalesce(c.is_dead, false) = false "
            "RETURN c.id, c.name, c.roles, c.gender, c.dob ORDER BY c.id",
            {"ids": cids}):
        k = cid in known
        label = (name or "") if k else name_knowledge.stranger_descriptor(
            list(roles or []), gender, shop_names._age_on(dob, today))
        out[cid] = {"cid": cid, "name": (name or "") if k else "", "known": k,
                    "label": label or "A stranger", "gender": gender or ""}
    return out


def _relations(conn, head):
    """{cid: relation} of the head's close kin ('spouse', 'child', 'parent', 'sibling',
    'grandchild'): the kin module's own reads (reeve_choosing.head_kin's sources)."""
    from db import kin, reeve_choosing
    rel = {}
    try:
        kids = set(kin.children_of(conn, head))
        for k in sorted(kids):
            for g in kin.children_of(conn, k):
                rel.setdefault(g, "grandchild")
        for c in kids:
            rel[c] = "child"
        for c in kin.parents_of(conn, head):
            rel[c] = "parent"
        for c in kin.siblings_of(conn, head):
            rel[c] = "sibling"
        for c in kin.answer(conn, "reeve_choosing.spouses_of", head, kin.g_spouses,
                            reeve_choosing._spouses_q):
            rel[c] = "spouse"
        for (w,) in _rows(conn,
                          "MATCH (s:Character)-[:WIDOW_OF]->(c:Character {id: $c}) "
                          "RETURN DISTINCT s.id ORDER BY s.id", {"c": head}):
            rel[w] = "spouse"
    except Exception as exc:
        print(f"[towns-book] the head's kin unread ({head}): {exc}")
    rel.pop(head, None)
    return rel


def _circle(conn, player_id, sid, head_cid, today, hidden=None):
    """The head's household (kin and those under his roof) and the town's notables, each a person
    of _people with `what` (fixed words: 'his wife', 'keeps the Old Crank'). The head himself is
    the page's own banner and is not repeated; no soul appears twice."""
    from db import post_engine, reeves, shop_names, sites
    hid = sites.hidden_ids(conn) if hidden is None else hidden
    household = set()
    try:
        household = set(post_engine._head_household(conn, sid))
    except Exception as exc:
        print(f"[towns-book] the household of {sid} unread: {exc}")
    notables = []
    try:
        notables = [
            n for n in reeves.town_notables(conn, sid, limit=12)
            if not (n[2] and n[2] in hid)
        ]
    except Exception as exc:
        print(f"[towns-book] the notables of {sid} unread: {exc}")
    household.discard(head_cid)
    people = _people(conn, player_id, list(household) + [n[0] for n in notables] + [head_cid], today)
    head = people.get(head_cid) or {}
    his = "her" if head.get("gender") == "Female" else "his"
    rel = _relations(conn, head_cid) if head_cid and household else {}

    rank = {"spouse": 0, "child": 1, "parent": 2, "sibling": 3, "grandchild": 4}
    hh = []
    for cid in household:
        p = people.get(cid)
        if not p:
            continue
        r = rel.get(cid)
        word = _REL_WORDS[r][1 if p["gender"] == "Female" else 0] if r else ""
        hh.append((rank.get(r, 9), p["label"].lower(), cid,
                   dict(p, what=f"{his} {word}" if word else f"of {his} household")))
    hh.sort(key=lambda t: t[:3])

    seen = set(household) | {head_cid, player_id}
    nb = []
    for cid, what, place_id in notables:
        p = people.get(cid)
        if not p or cid in seen:
            continue
        seen.add(cid)
        w = str(what or "")
        if w == reeves.HOUSEHOLDER_ROLE:
            words = "of one of the first families"
        elif w.startswith("master of"):
            words = w
        elif place_id and place_id != sid:
            try:
                called = shop_names.display_name(conn, place_id)
            except Exception:
                called = ""
            words = f"keeps {called}" if called else (f"the {w.lower()}" if w else "")
            words = words.replace("keeps The ", "keeps the ")
        else:
            words = w.lower()
        nb.append(dict(p, what=words))
    for p in [t[3] for t in hh] + nb:
        p.pop("gender", None)
    return {"household": [t[3] for t in hh], "notables": nb}


def _keepers_of(conn, sid, kinds):
    """{building id: keeper cid} for the place's signed buildings, three fixed-hop reads for the
    whole settlement. The SAME answer as shop_names._living_keeper per building (trade_engine.
    _master_of's rule): the living soul whose roles carry the trade's title, standing in the
    building itself first (lowest id), else in a room of it or a room's room (lowest id). `kinds`
    is {building id: trade subcategory}."""
    from db import reeves
    return reeves.living_keepers_of(conn, sid, kinds)


def _places(conn, player_id, sid, today, hidden=None):
    """The signed buildings of the place: its own non-Residential Structure nodes (the layout the
    in-town directory, key Z, lists), each with its painted title (shop_names) and its keeper (the
    living master of its trade, shop_names._living_keeper) - named only when the lord knows him.
    The client sorts them into the directory's groups by the same classifier (townTrades.ts)."""
    from db import clergy_gen, shop_names, sites
    hid = sites.hidden_ids(conn) if hidden is None else hidden
    rows = _rows(conn,
                 "MATCH (s:LocationNode {id: $id})-[:CONTAINS]->(b:LocationNode) "
                 "WHERE b.type = 'Structure' "
                 "RETURN b.id, coalesce(b.name, ''), coalesce(b.title, ''), b.blob ORDER BY b.id",
                 {"id": sid})
    out, keepers = [], {}
    kinds = {}
    for bid, name, title, raw in rows:
        if bid in hid:
            continue
        blob = clergy_gen._blob(raw)
        district = str(blob.get("charter_category") or "").strip()
        if district == "Residential":
            continue
        kind = str(blob.get("charter_subcategory") or "").strip() or name
        kinds[bid] = kind
        out.append({"id": bid, "name": name, "title": title, "kind": kind, "district": district})
    # The keepers of the whole place at once (a city has 60-90 signed buildings: one pair of
    # queries per building was ~400 reads on the shared connection).
    try:
        keepers = _keepers_of(conn, sid, kinds)
    except Exception as exc:
        print(f"[towns-book] the keepers of {sid} unread: {exc}")
        keepers = {}
    people = _people(conn, player_id, list(keepers.values()), today)
    for b in out:
        p = people.get(keepers.get(b["id"], ""))
        b["keeper"] = ({"cid": p["cid"], "name": p["name"], "known": p["known"], "label": p["label"]}
                       if p else None)
    return out


def _belongs(conn, m, sid, home_of, hid=frozenset()):
    """Does docket card `m` belong to place `sid`? Named by it (a choosing, a manor court, any ref
    that carries the place), a case of its court (town_court._of_town: the deed done there or a
    party living there), or a petition of one of its folk."""
    ref = m.get("ref") or {}
    for k in ("sid", "village", "settlement_id", "place_id", "town_id"):
        if ref.get(k) and ref.get(k) == sid:
            return True
    if ref.get("case_id"):
        try:
            from db import justice_engine, town_court
            case = justice_engine.case_of(conn, ref["case_id"])
            if case and (case.get("fort_id") or "") not in hid and town_court._of_town(conn, case, sid):
                return True
        except Exception as exc:
            print(f"[towns-book] case {ref.get('case_id')} unread: {exc}")
        return False
    if m.get("source") == "petition" and ref.get("cid"):
        cid = ref["cid"]
        if cid not in home_of:
            from db import post_engine
            try:
                home_of[cid] = post_engine.place_of_char(conn, cid)
            except Exception:
                home_of[cid] = None
        return home_of[cid] == sid
    return False


def _matters(conn, player_id, sid, hidden=None):
    """The open matters of the place: the cards the Matters window shows (matters.cached_docket -
    held cards left out, as there), those that _belong here. Each carries its id so the client
    opens the Matters window on it."""
    from db import matters, sites
    hid = sites.hidden_ids(conn) if hidden is None else hidden
    try:
        # the member docket (every adapter but the military one, no stakes: cached): no card of a
        # town carries the military world context's refs, and its lawful_causes build was the
        # heaviest read of a town's page
        docket = matters._member_docket(conn, player_id)
    except Exception as exc:
        print(f"[towns-book] the docket unread: {exc}")
        return []
    out, home_of = [], {}
    for m in docket or []:
        if not isinstance(m, dict) or not m.get("id"):
            continue
        if hid:
            ref = m.get("ref")
            if isinstance(ref, dict) and any(isinstance(v, str) and v in hid for v in ref.values()):
                continue
        if not _belongs(conn, m, sid, home_of, hid=hid):
            continue
        due = int(m.get("due_day") or 0)
        out.append({"id": m["id"], "line": str(m.get("line") or ""),
                    "source_label": str(m.get("source_label") or ""),
                    "glyph": str(m.get("glyph") or "scroll"),
                    "band": str(m.get("band") or ""),
                    "due_day": due, "due_s": _ord_s(due) if due else ""})
    return out


def _seal(conn, player_id, county):
    """The title that pays for the county's works and that the work order goes out under: the
    county's own (finance_works._payers' rule), else the lord's highest. '' when he holds none."""
    from db import finance_works as fw
    try:
        county_title, top = fw._payers(conn, player_id, "", county)
    except Exception:
        return ""
    return county_title or top or ""


def _hidden_work_keys(conn, county, keys, built_keys, hidden) -> frozenset:
    """Work keys in `keys` whose only site in `county` is in `hidden` (so the land refuses them as
    `no_mine` / `no_site`, counted in `barred` and omitted from `offers`). Empty on old worlds."""
    if not hidden or not county:
        return frozenset()
    from db import econ_catalog as ec, town_character as tch
    want_mine = bool(keys & {"mine_works", "ind:mine"}) and "mine_works" not in built_keys
    bound = {
        k[4:] for k in keys
        if k.startswith("ind:") and k not in built_keys and k[4:] in ec.SITE_BOUND_KINDS
    }
    if not want_mine and not bound:
        return frozenset()
    vis_pairs, hid_pairs = tch._county_site_pairs(conn, county, hidden)
    out = set()
    if want_mine:
        has_hid_mine = any(p[0] == "mine" for p in hid_pairs)
        has_vis_mine = any(p[0] == "mine" for p in vis_pairs)
        if has_hid_mine and not has_vis_mine:
            out.update(keys & {"mine_works", "ind:mine"})
    settle_kinds = None
    for ik in sorted(bound):
        if (ik, "") in hid_pairs and (ik, "") not in vis_pairs:
            if settle_kinds is None:
                settle_kinds = tch._county_visible_settlement_kinds(conn, county, hidden)
            if ik not in settle_kinds:
                out.add(f"ind:{ik}")
    return frozenset(out)


def _entry_where(conn, state, county, player_id, key, site_id, place_id, where_text=""):
    """(where_text, place_id) for an active or built work entry."""
    from db import sites, work_sites
    if where_text:
        return str(where_text), place_id
    w = work_sites.resolve(conn, state, county, key, lord_cid=player_id, place_id=place_id or site_id)
    if w["ok"]:
        return w["where_text"], place_id or w["place_id"]
    if not site_id and not place_id:
        return "", None
    if str(place_id or "").startswith("xing:"):   # WP-TOLL: a crossing (no node of its own): its road's ends
        ends = str(place_id)[5:].split("|")[:2]
        en = work_sites._names_of(conn, ends)
        ok = len(ends) == 2 and en.get(ends[0]) and en.get(ends[1])
        return (f"at the crossing on the road from {en[ends[0]]} to {en[ends[1]]}" if ok else ""), place_id
    names = work_sites._names_of(conn, [site_id, place_id])
    sname, pname = names.get(str(site_id or ""), ""), names.get(str(place_id or ""), "")
    if site_id:
        sr = next((s for s in sites.county_sites(conn, county) if s["id"] == site_id), None) or {}
        if place_id and place_id != site_id:
            sk = sr.get("kind") or ""
            return (f"at the {sk} by {pname}" if (sk and pname) else f"at the {sname or sk}" if (sname or sk) else ""), place_id
        label = sname or (f"{sr['ore']} Mine" if sr.get("ore") else "Mine")
        return (f"at {sname}" if sname else f"at the {label}"), place_id or site_id
    if pname and place_id != county:
        return (f"at {pname}" if key in work_sites.CASTLE_KEYS else f"in {pname}"), place_id
    return "", place_id


def _works(conn, player_id, county, kind, hidden=None, sid=None):
    """The county's works as this page shows them (finance_works.view; one work at a time per
    county): the active one (`active` when here, else `elsewhere` with `where_text`), the built
    ones here, and the works this place can order (`place_id`, `where_text`)."""
    from db import finance_engine as fe, finance_works as fw, sites, work_sites
    keys = works_of_kind(kind)
    # THE RIGHT PAGE (P5 fix H5): a work that stands in a town or village of the county is shown on
    # THAT place's page, whatever kind of work it is (a vineyard, a village's mill, a row deepened in
    # its town); a work at a wild site or of the whole county, on the page of its kind
    page_keys = (TOWN_WORKS | VILLAGE_WORKS) if sid else keys
    settle = {r[0]: (r[1], float(r[2] or 0.0), float(r[3] or 0.0)) for r in _rows(
        conn, "MATCH (co:LocationNode {id: $id})-[:CONTAINS]->(s:LocationNode) "
              "WHERE s.type IN ['Settlement', 'Village'] RETURN s.id, s.type, s.x, s.y", {"id": county})} if sid else {}
    settle_ids = set(settle)

    def _xing_place(tok):
        # WP-TOLL: a crossing's token (crossings.site_token, "xing:a|b|x|y") -> the place whose page shows its
        # toll house: the road end that is a town of this county (the nearer when both are), else a village
        # end; when neither end is (a castle's road to the next county), the county's town nearest the
        # crossing, else its nearest village (review 11-29: a crossing no page shows can never be tolled)
        try:
            a, b, x, y = str(tok)[5:].rsplit("|", 3)
            x, y = float(x), float(y)
        except ValueError:
            return None
        ends = [e for e in (a, b) if e in settle] or list(settle)
        ends = [e for e in ends if settle[e][0] == "Settlement"] or ends
        return min(ends, key=lambda e: (math.hypot(settle[e][1] - x, settle[e][2] - y), e)) if ends else None

    def _here(k, pids):
        if k == "toll_house" and sid:      # WP-TOLL: only the town at its own crossing, never every town
            return sid in [_xing_place(p) for p in pids if str(p or "").startswith("xing:")]
        at = [p for p in pids if p and p in settle_ids]
        return (sid in at) if (sid and at) else (k in keys)

    tid = _seal(conn, player_id, county)
    out = {"county_id": county, "title_id": tid, "active": None, "elsewhere": None,
           "built": [], "offers": [], "barred": 0}
    try:
        state = fe._load_state(conn)
        hid = sites.hidden_ids(conn, viewer_cid=player_id, state=state) if hidden is None else hidden
        econ_st = fw._get_econ_for_needs(conn, state)
        if isinstance(econ_st, dict):
            state = {**state, "_econ": econ_st}
        title = {"id": tid or "", "holder_cid": player_id, "county_ids": [county]}
        v = fw.view(conn, state, title)
        row = next((c for c in v.get("counties") or [] if c.get("county_id") == county), None)
        raw_works = fw.works_of(fw._county_blob(conn, county)) if row else {}
    except Exception as exc:
        print(f"[towns-book] the works of {county} unread: {exc}")
        return out
    if not row:
        return out
    w_now = ((state.get("military") or {}).get(tid) or {}).get("walls") if tid else None

    def _does(k, src, pid, site=None):
        # what the work does HERE (bugs/triaged/20261120-120256-it-would-be-good-to-list-the-benefits-of;
        # Neon #11): view() reads the county's default site, so a county with two towns would show town A's
        # wall or industry level on town B's page - recompute with this entry's own place
        return {"benefits": fw.work_benefits(k, conn, county, econ_st, place_id=pid, site_id=site,
                                             walls_now=w_now if isinstance(w_now, int) else None),
                "upkeep": str((src or {}).get("upkeep") or ""), "upkeep_d": int((src or {}).get("upkeep_d") or 0)}

    raw_act, raw_built = raw_works.get("active") or {}, raw_works.get("built") or {}
    built_keys = {b.get("key") for b in row.get("built") or []}
    act = row.get("active")
    check_keys = page_keys | (frozenset((act["key"],)) if act and act.get("key") else frozenset())
    hid_keys = _hidden_work_keys(conn, county, check_keys, built_keys, hid)
    if act and act.get("key") not in hid_keys:
        akey, a_sid, a_pid = act.get("key"), act.get("site_id"), act.get("place_id")
        if not ((a_sid and a_sid in hid) or (a_pid and a_pid in hid)):
            a_wt = str(act.get("where_text") or "")
            if sid and "place_id" not in raw_act and akey in work_sites.TOWN_KEYS:
                w_here = work_sites.resolve(conn, state, county, akey, lord_cid=player_id, place_id=sid)
                if w_here["ok"]:
                    a_wt, a_pid = w_here["where_text"], sid
            a_wt, a_pid = _entry_where(conn, state, county, player_id, akey, a_sid, a_pid, a_wt)
            if not (a_pid and a_pid in hid):
                if _here(akey, [a_pid]):
                    out["active"] = {**{k: act.get(k) for k in (
                        "key", "name", "weeks", "weeks_done", "weeks_left", "stalled", "cost_d", "paid_d",
                        "remaining_d", "next_d", "next_on", "corvee",
                        "place_name", "visit_id", "slot_index", "build_stage")}, "where_text": a_wt, "place_id": a_pid,
                        **_does(akey, act, a_pid, a_sid)}
                else:
                    out["elsewhere"] = {"key": akey, "name": act.get("name") or "",
                                        "weeks_left": int(act.get("weeks_left") or 0),
                                        "where_text": a_wt, "place_id": a_pid,
                                        "place_name": act.get("place_name"),
                                        "visit_id": act.get("visit_id"),
                                        "slot_index": act.get("slot_index")}
    for b in row.get("built") or []:
        bkey = b.get("key")
        b_ent = raw_built.get(bkey) if isinstance(raw_built.get(bkey), dict) else {}
        b_sid, b_pid = b_ent.get("site_id"), b_ent.get("place_id")
        if bkey not in page_keys or bkey in hid_keys or (b_sid and b_sid in hid) or (b_pid and b_pid in hid):
            continue
        b_pids = list(b_ent.get("place_ids") or [])          # H6: every place it stands in
        if sid and sid in b_pids and b_pid != sid:
            b_pid = sid
        # WP-TOLL: of the county's toll houses, every one at this town's own crossings (one row each;
        # the stored where_text belongs to one crossing only, so another formats its own ends)
        at_pids = ([p for p in (b_pids or [b_pid]) if _xing_place(p) == sid] or [b_pid]
                   if bkey == "toll_house" and sid else [b_pid])
        for a_p in at_pids:
            b_wt0 = ((b_ent.get("where_text") or "")
                     if (bkey != "toll_house" or not sid or a_p == b_ent.get("place_id")) else "")
            b_wt, a_p = _entry_where(conn, state, county, player_id, bkey, b_sid, a_p, b_wt0)
            if (a_p and a_p in hid) or not _here(bkey, b_pids or [a_p]):
                continue
            out["built"].append({"key": b["key"], "name": b["name"], "condition": int(b.get("condition") or 0),
                                 "effect_intact": bool(b.get("effect_intact")), "where_text": b_wt, "place_id": a_p,
                                 **_does(bkey, b, a_p, b_sid)})
    # R3 EVENLY (P5 fix H2): a work the LAND refuses - its only site hidden from him, or none at all -
    # is left out and never counted, so the page reads the same either way; `barred` counts only the
    # works refused for something the lord could act on that are not offered here
    for key in sorted(page_keys):
        s = (row.get("startable") or {}).get(key)
        if not s or key in hid_keys:
            continue
        reason = s.get("reason") or ""
        if reason == "already_active":
            # can_start answers the work in hand FIRST: ask the land too, so a work the land never
            # allows is not offered just because the builders are busy elsewhere
            if (key in built_keys and not key.startswith("ind:") and key not in work_sites.EXTRACTIVE_KEYS
                    and not work_sites.per_place(key)):
                continue
            try:
                land = fw.needs_for(conn, state, county, key, player_id)
            except Exception:
                land = None
            if land == "already_built" or land in _LAND_REASONS:
                continue
        if reason in ("already_built", "unknown_work") or reason in _LAND_REASONS:
            continue
        req = sid if sid else None
        if key == "toll_house" and sid:
            # WP-TOLL: resolve wants a crossing's token, never the town's id: this town's best untolled
            # crossing (toll_sites' order), the one the order then builds at; none of its own -> not offered
            from db import crossings
            req = next((c["token"] for c in crossings.toll_sites(conn, county)[0]
                        if _xing_place(c["token"]) == sid), None)
            if req is None:
                continue
        w = work_sites.resolve(conn, state, county, key, lord_cid=player_id, place_id=req)
        if (key in built_keys and not key.startswith("ind:") and not work_sites.per_place(key)
                and not (w["ok"] and not w["deepen"])):
            continue
        if not w["ok"]:
            if (w.get("reason") or "no_site") not in _LAND_REASONS and w.get("reason") not in (
                    "already_built", "unknown_work"):
                out["barred"] += 1
            continue
        if (w.get("site_id") and w["site_id"] in hid) or (w.get("place_id") and w["place_id"] in hid):
            continue
        if not _here(key, [w.get("place_id")]):
            continue
        if not tid:
            s = dict(s, ok=False, reason="not_yours")
            reason = "not_yours"
        out["offers"].append({"key": key, "name": s.get("name") or "", "cost_d": int(s.get("cost_d") or 0),
                              "first_d": int(s.get("first_d") or s.get("half_d") or 0),
                              "months": int(s.get("months") or 1), "weeks": int(s.get("weeks") or 0),
                              "corvee": bool(s.get("corvee")), "ok": bool(s.get("ok")),
                              "reason": reason, "where_text": str(w.get("where_text") or ""),
                              "place_id": w.get("place_id"), **_does(key, s, w.get("place_id"), w.get("site_id"))})
    out["offers"].sort(key=lambda o: (not o["ok"], o["cost_d"], o["key"]))
    return out


def place_view(conn, player_id, sid):
    """-> the drill-ins of one place of the seat county, or None when `sid` is not one:
    {id, name, kind, circle: {household, notables}, places, matters, works, fortune}."""
    from db import clergy_gen, econ, sites
    pr = _place_row(conn, player_id, sid)
    if pr is None:
        return None
    hidden = sites.hidden_ids(conn, viewer_cid=player_id)
    if sid in hidden or pr[0] in hidden:
        return None
    county, name, stype, blob = pr
    kind = "Village" if stype == "Village" else clergy_gen._kind(name, blob)
    _today_ord, today = econ.world_date(conn)
    head = ""
    try:
        hr = _rows(conn,
                   "MATCH (c:Character)-[h:HEADS]->(l:LocationNode {id: $id}) "
                   "WHERE coalesce(c.is_dead, false) = false "
                   "RETURN c.id ORDER BY coalesce(h.since_day, 0) DESC, c.id",
                   {"id": sid})
        head = hr[0][0] if hr else ""
    except Exception as exc:
        print(f"[towns-book] the head of {sid} unread: {exc}")
    return {"id": sid, "name": name, "kind": kind, "county_id": county,
            "circle": _circle(conn, player_id, sid, head, today, hidden=hidden),
            "places": _places(conn, player_id, sid, today, hidden=hidden),
            "matters": _matters(conn, player_id, sid, hidden=hidden),
            "works": _works(conn, player_id, county, kind, hidden=hidden, sid=sid),
            "fortune": _fortune(blob)}
