"""reeve_choosing.py - THE YEARLY CHOOSING OF THE REEVE (Living Towns, 2026-11-11).

The user's decision (11-09): "the town chooses its reeve YEARLY, the lord may OVERRULE, it comes to
him as a MATTER by LETTER". Specs: logs/towns2/WP-R.md (R1), WP-R2.md and Argon's review.

WHAT HAPPENS, at Michaelmas (29 September), for every Settlement and Village of the lord's SEAT
county (render_ride.seat_county: the places whose heads ride to his keep):
  1. the town chooses (by rule, deterministic per place and year) and the choice stands AT ONCE:
       * the sitting head is KEPT unless he is dead, gaoled or absent, or
         `crooked` - at least two written souls of the place know a deed of his embezzlement
         (counted directly on KNOWS_DEED: a skim is a PRIVATE deed, so common_knowledge, which
         counts only public ones, never sees it), or
         `long` - he has held the office REEVE_LONG_YEARS or more and a stable roll
         (LONG_CHANGE_P) says the town wants a change;
       * otherwise the town's choice is the first eligible of reeves.town_notables: an adult
         commoner of the place, alive, at liberty, not the sitting head or his close kin (the
         lord may still name one by overrule), not the keeper of the town's only inn. Where nobody
         is eligible: a dead or vacant office is filled by a minted soul (reeves._mint_reeve), a
         crooked or long-serving head is simply kept.
     The head and how he came to it live on the HEADS edge (one store): `kind` 'reeve' is the
     town's own choice, 'lord' the lord's pick; `since_day` is the day. The Towns book reads them.
  2. the head writes to the lord (the chosen head; kept, the sitting one) through the existing
     NPC-to-lord letter path (bearer._letter_to_lord; word.LETTER_PURPOSES["reeve_choice"]): the
     model writes it, from the facts the code deals. The letter's arrival is how the lord learns
     of it (no toast); the matter is HELD on it (bearer) until he reads it, or a head stands before
     him in talk (matters.for_members).
  3. the matter (matters._adapt_reeve_choices) is a VIEW over matters_state["reeve_choices"][sid]:
       {"year", "day", "kind": "kept"|"new", "why", "chosen", "sitting", "sitting_since",
        "sitting_kind", "style", "place", "state": "open"|"confirmed"|"overruled"|"lapsed",
        "applied", "letter_id", "answered_day", "final"}
     (the store's keys are place ids). Open for DUE_DAYS; unanswered, it lapses and the town's
     choice stands (no penalty).
  4. confirm_reeve: nothing else changes. overrule_reeve (choices: another soul of the place, or
     the old head kept): HEADS moves to his pick, a PUBLIC deed `overrule_choice` is recorded
     (actor the lord, victim the town's chosen) and the written souls of the place are told of it at
     once, so the town judges him by its own values (virtues.judge, through deeds.learn). A second
     overruling of one choosing is refused (the state is no longer open).

THE DAY PASS (daily_pass, tick_engine._run_day_passes_impl, which the live clock AND the Span run)
is idempotent per (place, year): it has no cursor of its own - Michaelmas is chosen for any place
lacking this year's entry while the date is within WINDOW_DAYS after it, so a jump over the day still
chooses and a second pass the same day is a no-op.

THE LIBERTY OF FREE ELECTION (db/town_liberties.py). All of the above is a town that HOLDS it (every
place not yet dealt does, as ever). A town WITHOUT it has no choosing: the lord names its head, and
the Michaelmas letter is the head's asking him to - entry["lord_names"]. The town's rule still finds
whom it would have (decide), but nothing moves until the lord answers: confirm_reeve names the
proposed man (HEADS kind 'lord'), overrule_reeve names another or keeps the old head, a lapse leaves
the sitting head where he is, and no overruling is recorded (the lord set no choice of the town's
aside). Only an office left EMPTY (dead, vacant) is filled at once, by the lord's steward, kind
'lord', for the lord to confirm or change: the render ride cannot go without a head.

Nothing here speaks for anyone: the letter's words are the model's (or wait); the card's lines and
the answer's lines are fixed narration of the facts. No new column, no ALTER TABLE.
"""
import datetime
import zlib

STATE_KEY = "reeve_choices"
DUE_DAYS = 30                 # the matter lapses (the town's choice stands) this long after Michaelmas
WINDOW_DAYS = 30              # a pass this long after Michaelmas still holds the choosing
REEVE_LONG_YEARS = 7          # a head this long in office may be changed on a stable roll
LONG_CHANGE_P = 0.35
CROOKED_WITNESSES_MIN = 2     # written souls of the place who know his embezzlement
CROOKED_MEMORY_DAYS = 400     # the choosing weighs the last year's reckoning, not a forgotten one
NOTABLES_LIMIT = 12
CHOICES_MAX = 8               # names offered to the lord when he overrules
TELL_MAX = 12                 # written souls of a place told of an overruling at once
NO_NAME = "a name unknown to you"
_UNKNOWN_VIAS = ("saw_unknown", "told_unknown", "pieced_unknown")
WHY_KEYS = ("dead", "vacant", "gaoled", "crooked", "long")


# ------------------------------------------------------------------ small reads

def _mt():
    from db import matters
    return matters


def _rows(conn, q, p=None):
    res = conn.execute(q, p or {})
    out = []
    while res.has_next():
        out.append(res.get_next())
    return out


def _name(conn, cid):
    if not cid:
        return ""
    rows = _rows(conn, "MATCH (c:Character {id: $c}) RETURN c.name", {"c": cid})
    return (rows[0][0] if rows and rows[0][0] else "") or ""


def _alive(conn, cid):
    from db import clergy_gen
    return bool(cid) and bool(clergy_gen._alive(conn, cid))


def _h01(key):
    return (zlib.crc32(str(key).encode("utf-8")) & 0xFFFFFFFF) / 4294967296.0


def matter_id(sid, year):
    return f"reeve_choice:{sid}:{int(year)}"


def michaelmas_ord(year):
    return datetime.date(int(year), 9, 29).toordinal()


def is_michaelmas(day_ord):
    d = datetime.date.fromordinal(int(day_ord))
    return (d.month, d.day) == (9, 29)


def _now_abs(conn):
    from db import post_engine as pe
    return int(pe._now_abs(conn))


# ---------------------------------------------------------------------- the store

def load(conn):
    """The store: {place id: entry}. A fresh dict every call (the matters state is re-read)."""
    rc = _mt().load_matters_state(conn).get(STATE_KEY)
    return rc if isinstance(rc, dict) else {}


def save(conn, rc):
    """ONE short write of the matters state, never inside a transaction (the bearer's own rule:
    it re-reads the state, so what it holds is never lost by this write)."""
    mt = _mt()
    ms = mt.load_matters_state(conn)
    ms[STATE_KEY] = rc
    mt.save_matters_state(conn, ms)


def open_entries(conn):
    """[(place id, entry)] still open and whose chosen soul lives, in place-id order."""
    out = []
    for sid, e in sorted(load(conn).items()):
        if not isinstance(e, dict) or e.get("state") != "open":
            continue
        if not _alive(conn, e.get("chosen") or ""):
            continue            # the town's choice died before the lord answered: nothing to answer
        out.append((sid, e))
    return out


def entry_of(conn, sid):
    e = load(conn).get(sid)
    return e if isinstance(e, dict) else None


# ----------------------------------------------------------------- the places

def places(conn, pid):
    """[(place id, name, type)] of the lord's SEAT county (the places whose heads ride to his keep,
    render_ride.plan's own list), in id order."""
    from db import render_ride
    county = render_ride.seat_county(conn, pid)
    if not county:
        return []
    return [(r[0], r[1] or "", r[2]) for r in _rows(
        conn,
        "MATCH (co:LocationNode {id: $id})-[:CONTAINS]->(s:LocationNode) "
        "WHERE s.type = 'Settlement' OR s.type = 'Village' "
        "RETURN s.id, s.name, s.type ORDER BY s.id", {"id": county})]


def _raise_place(conn, sid):
    """A town the lord has not visited has no keepers yet (generate_on_demand raises them on a
    first showing): at its choosing the place is stamped and its working buildings peopled, so
    the town has notables to choose from. Bounded: three passes of twelve buildings. Takes the
    generation lock without waiting - when another generation holds it, the choosing goes on with
    whoever the place has (a dead or vacant office still gets a minted soul)."""
    from db import reeves
    try:
        reeves.seat_stamped(conn, sid)
    except Exception as exc:
        print(f"[reeve-choosing] {sid} not stamped: {exc}")
    try:
        from db import generate_on_demand
    except Exception:
        return
    lock = None
    try:
        import world_api
        lock = world_api._generation_lock
    except Exception:
        lock = None
    if lock is not None and not lock.acquire(blocking=False):
        print(f"[reeve-choosing] {sid} not peopled: another generation holds the lock")
        return
    try:
        for _ in range(3):
            res = generate_on_demand.ensure_keepers_and_titles(conn, sid, budget=12)
            if not res or (int(res.get("staffed", 0)) == 0 and int(res.get("titled", 0)) == 0):
                break
    except Exception as exc:
        print(f"[reeve-choosing] {sid} not peopled: {exc}")
    finally:
        if lock is not None:
            lock.release()


# ------------------------------------------------------------- who the town may pick

def _souls_of(conn, sid):
    """Every soul anchored in the place: at its node, in a structure, in a room (the household
    contract post_engine._fort_staff reads, ids only)."""
    ids = set()
    for q in (
        "MATCH (c:Character)-[:LOCATED_IN]->(f:LocationNode {id: $id}) RETURN c.id",
        "MATCH (f:LocationNode {id: $id})-[:CONTAINS]->(b:LocationNode)<-[:LOCATED_IN]-(c:Character) "
        "WHERE b.type = 'Structure' RETURN c.id",
        "MATCH (f:LocationNode {id: $id})-[:CONTAINS]->(b:LocationNode)-[:CONTAINS]->(r:LocationNode)"
        "<-[:LOCATED_IN]-(c:Character) WHERE b.type = 'Structure' RETURN c.id",
    ):
        ids.update(r[0] for r in _rows(conn, q, {"id": sid}) if r[0])
    return ids


def written_souls(conn, sid):
    """The WRITTEN souls of the place: living, not thin (is_placeholder), not the lord. Only these
    hold deeds (the Word never runs through thin souls, on purpose)."""
    ids = sorted(_souls_of(conn, sid))
    if not ids:
        return []
    return [r[0] for r in _rows(
        conn,
        "MATCH (c:Character) WHERE c.id IN $ids AND coalesce(c.is_dead, false) = false "
        "AND coalesce(c.is_placeholder, false) = false AND NOT ('Player' IN c.roles) "
        "RETURN c.id ORDER BY c.id", {"ids": ids})]


def crooked_witnesses(conn, sid, head, d_ord):
    """How many written souls of the place (not the head) know a deed of embezzlement of his,
    done within CROOKED_MEMORY_DAYS: not through an unknown-doer via, not hushed, not
    disbelieved. KNOWS_DEED is read directly - an embezzlement is a PRIVATE deed, and
    common_knowledge counts only public ones."""
    from db import deeds
    if not head:
        return 0
    lo = (int(d_ord) - CROOKED_MEMORY_DAYS) * 1440
    dids = [r[0] for r in _rows(
        conn,
        "MATCH (h:Character {id: $h})-[ri:INVOLVED_IN]->(d:Deed) "
        "WHERE ri.role = 'actor' AND d.kind = 'embezzlement' AND d.minute >= $lo "
        "RETURN d.id ORDER BY d.id", {"h": head, "lo": lo})]
    if not dids:
        return 0
    souls = [c for c in written_souls(conn, sid) if c != head]
    if not souls:
        return 0
    wc = deeds.has_word_cols(conn)
    extra = ", r.belief, r.hushed_by" if wc else ""
    knowers = set()
    for row in _rows(
            conn,
            "MATCH (c:Character)-[r:KNOWS_DEED]->(d:Deed) "
            "WHERE c.id IN $s AND d.id IN $d "
            f"RETURN c.id, r.via{extra} ORDER BY c.id", {"s": souls, "d": dids}):
        via = row[1] or ""
        belief, hushed = (row[2], row[3]) if wc else ("", "")
        if via in _UNKNOWN_VIAS or hushed:
            continue
        if deeds.belief_of(via, belief or "") == "disbelieved":
            continue
        knowers.add(row[0])
    return len(knowers)


def _sole_innkeepers(conn, sid):
    """The keeper of the town's only inn (nobody when it has none or several): the town does not
    choose the man whose inn would then stand empty on every render day. A drinking house is what
    db/venues names by an EXACT subcategory lookup (inn, tavern, alehouse...), never a substring
    test: a skinner's shop is no inn."""
    from db import clergy_gen, shop_names, venues
    inns = []
    for bid, raw in _rows(
            conn,
            "MATCH (s:LocationNode {id: $id})-[:CONTAINS]->(b:LocationNode) "
            "WHERE b.type = 'Structure' RETURN b.id, b.blob ORDER BY b.id", {"id": sid}):
        blob = clergy_gen._blob(raw)
        sub = str(blob.get("charter_subcategory") or "")
        if venues.kind_for_subcategory(sub) is not None:
            inns.append((bid, sub))
    if len(inns) != 1:
        return set()
    try:
        keeper = shop_names._living_keeper(conn, inns[0][0], inns[0][1])
    except Exception:
        keeper = None
    return {keeper["cid"]} if keeper and keeper.get("cid") else set()


def _free(conn, cid):
    """Alive and at liberty (no prisoner's edge)."""
    if not _alive(conn, cid):
        return False
    try:
        from db import dungeon
        if dungeon.edge_of(conn, cid):
            return False
    except Exception:
        pass
    return True


def _eligible(conn, cid, today):
    """An adult commoner at liberty: 18 or more, not noble, holding no title, not the lord."""
    from db import reeves
    if not _free(conn, cid):
        return False
    rows = _rows(conn, "MATCH (c:Character {id: $c}) "
                       "RETURN c.dob, coalesce(c.is_noble, false), c.roles", {"c": cid})
    if not rows:
        return False
    dob, noble, roles = rows[0]
    age = reeves._age_years(dob, today)
    if age is None or age < 18 or noble or "Player" in [str(r) for r in (roles or [])]:
        return False
    if _rows(conn, "MATCH (c:Character {id: $c})-[:HOLDS_TITLE]->(t:TitleNode) "
                   "RETURN t.id ORDER BY t.id LIMIT 1", {"c": cid}):
        return False
    return True


def _spouses_q(conn, cid):
    from db import kin
    out = kin._ids(
        conn,
        "MATCH (a:Character {id: $id})-[:MARRIED_TO]-(b:Character) "
        "WHERE coalesce(b.is_dead, false) = false RETURN DISTINCT b.id",
        {"id": cid},
    )
    out.discard(cid)
    return out


def head_kin(conn, cid):
    """Living close kin of `cid` (spouse or surviving widow, children, parents, siblings,
    grandchildren): a head is never succeeded by his own household by the town's rule."""
    if not cid:
        return set()
    from db import kin
    out = set(kin.close_kin(conn, cid, include_self=False))
    try:
        out |= set(kin.answer(conn, "reeve_choosing.spouses_of", cid, kin.g_spouses, _spouses_q))
    except Exception:
        pass
    try:
        for (w,) in _rows(
            conn,
            "MATCH (s:Character)-[:WIDOW_OF]->(c:Character {id: $c}) "
            "WHERE coalesce(s.is_dead, false) = false RETURN DISTINCT s.id ORDER BY s.id",
            {"c": cid},
        ):
            if w and w != cid:
                out.add(w)
    except Exception:
        pass
    return out


def candidates(conn, sid, exclude, d_ord, allow_kin=False):
    """[(cid, what)] the town (or the lord, overruling) may name, in town_notables order. The
    town's own pick passes over the excluded head's close kin; `allow_kin=True` lets the lord's
    overrule choices still offer them. A CITY's choice prefers a GUILD MASTER
    (db/city_life.py: the richest keeper of each craft, the richest first): they are read before
    the rest of the notables."""
    from db import reeves
    today = datetime.date.fromordinal(int(d_ord))
    barred = set(exclude) | _sole_innkeepers(conn, sid)
    if not allow_kin:
        for ex in sorted(x for x in exclude if x):
            barred |= head_kin(conn, ex)
    out = []
    try:
        from db import city_life
        first = list(city_life.masters(conn, sid, int(d_ord)))
    except Exception as exc:
        print(f"[reeve-choosing] guild masters of {sid} unread: {exc}")
        first = []
    for cid, what, _place in first + list(reeves.town_notables(conn, sid, NOTABLES_LIMIT)):
        if cid in barred or any(cid == c for c, _w in out):
            continue
        if _eligible(conn, cid, today):
            out.append((cid, what))
    return out


# ---------------------------------------------------------------- the choosing

def _head_rows(conn, sid):
    """[(cid, since_day, kind, alive)] of the HEADS edges of the place, the newest first (read
    only: reeves._read_and_heal_head would delete a dead holder before the town could say why)."""
    from db import clergy_gen
    rows = _rows(
        conn,
        "MATCH (c:Character)-[h:HEADS]->(l:LocationNode {id: $id}) "
        "RETURN c.id, coalesce(h.since_day, 0), coalesce(h.kind, 'reeve') "
        "ORDER BY coalesce(h.since_day, 0) DESC, c.id", {"id": sid})
    return [(c, int(s or 0), str(k or "reeve"), bool(clergy_gen._alive(conn, c)))
            for c, s, k in rows]


def decide(conn, sid, d_ord):
    """What the town does at Michaelmas `d_ord`: {"kind": "kept"|"new", "why", "sitting",
    "sitting_since", "sitting_kind", "chosen" ('' = mint one)}. Reads only (the place is raised
    before this is asked)."""
    year = datetime.date.fromordinal(int(d_ord)).year
    rows = _head_rows(conn, sid)
    living = [r for r in rows if r[3]]
    dec = {"kind": "kept", "why": "", "sitting": "", "sitting_since": 0,
           "sitting_kind": "reeve", "chosen": ""}
    why = ""
    if living:
        sitting, since, kind, _a = living[0]
        dec.update(sitting=sitting, sitting_since=since, sitting_kind=kind, chosen=sitting)
        if not _free(conn, sitting):
            why = "gaoled"
        elif crooked_witnesses(conn, sid, sitting, d_ord) >= CROOKED_WITNESSES_MIN:
            why = "crooked"
        elif since and (int(d_ord) - since) >= REEVE_LONG_YEARS * 365 \
                and _h01(f"reeve_long|{sid}|{year}") < LONG_CHANGE_P:
            why = "long"
    else:
        why = "dead" if rows else "vacant"
        if rows:
            dec["sitting"] = rows[0][0]
            dec["sitting_since"] = rows[0][1]
            dec["sitting_kind"] = rows[0][2]
    if not why:
        return dec
    pick = candidates(conn, sid, {dec["sitting"]}, d_ord)
    if pick:
        dec.update(kind="new", why=why, chosen=pick[0][0])
    elif why in ("dead", "vacant", "gaoled"):
        dec.update(kind="new", why=why, chosen="")           # mint one: the office cannot stand empty
    # crooked / long and nobody fit to follow him: the town keeps him (kind stays 'kept')
    return dec


def _mint(conn, sid, wire_heads=True):
    from db import reeves
    salt, free = reeves._first_free_id(conn, sid)
    if not free:
        return ""
    reeves._mint_reeve(conn, free, sid, salt, wire_heads=wire_heads)
    return free


def choose_place(conn, pid, sid, name, d_ord, rc):
    """The town's choosing at Michaelmas `d_ord`. Writes the entry FIRST (so a save mid-choosing
    never chooses twice), then moves the head, then sends the letter. -> True when it chose."""
    from db import reeves
    year = datetime.date.fromordinal(int(d_ord)).year
    cur = rc.get(sid)
    if isinstance(cur, dict) and int(cur.get("year") or 0) == year:
        return False
    _raise_place(conn, sid)
    dec = decide(conn, sid, d_ord)
    lord_names = not _free_election(conn, sid)
    if dec["kind"] == "new" and not dec["chosen"]:
        # a choice that waits on the lord's naming (the sitting head is gaoled, no charter to
        # choose) mints the soul WITHOUT the office's edge: the sitting head holds it until the
        # lord names (set_reeve), and a second live HEADS edge would have the heal drop one
        dec["chosen"] = _mint(conn, sid, wire_heads=not (lord_names and dec["why"] not in ("dead", "vacant")))
        if not dec["chosen"]:
            dec.update(kind="kept", why="", chosen=dec["sitting"])
    if not dec["chosen"]:
        return False                       # no head, nobody to mint: nothing to write about
    e = {"year": year, "day": int(d_ord), "kind": dec["kind"], "why": dec["why"],
         "chosen": dec["chosen"], "sitting": dec["sitting"],
         "sitting_since": int(dec["sitting_since"]), "sitting_kind": dec["sitting_kind"],
         "style": reeves.style_of(conn, sid), "place": name, "state": "open",
         "applied": False, "letter_id": "", "answered_day": 0}
    if lord_names:
        # no charter to choose: the lord names. A head still sitting stays until he does; an empty
        # office is filled for him at once (kind 'lord') so the render has someone to carry it
        e["lord_names"] = True
        e["pending"] = bool(dec["kind"] == "new" and dec["why"] not in ("dead", "vacant"))
    rc[sid] = e
    save(conn, rc)
    finish_entry(conn, pid, sid, e, rc)
    print(f"[reeve-choosing] {name or sid} {year}: {dec['kind']} ({dec['why'] or 'no cause'}) "
          f"-> {e['chosen']}")
    return True


def _free_election(conn, sid):
    """Does the town hold the liberty of choosing its own reeve (db/town_liberties.py)?"""
    try:
        from db import town_liberties
        return bool(town_liberties.held(conn, sid, "election"))
    except Exception as exc:
        print(f"[reeve-choosing] liberties unread ({sid}): {exc}")
        return True


def finish_entry(conn, pid, sid, e, rc):
    """The choosing's two follow-ups, each done once and healed if a save cut them short: the head
    moves (HEADS) and the head's letter goes. Idempotent."""
    from db import reeves
    if e.get("state") != "open":
        return
    if not e.get("applied"):
        if e["kind"] == "new" and not e.get("pending"):
            if reeves.set_reeve(conn, sid, e["chosen"], kind="lord" if e.get("lord_names") else "reeve",
                                day_ord=int(e["day"])) is None:
                e["state"] = "lapsed"          # the chosen soul is gone: the office heals itself
                e["note"] = "the chosen soul was gone"
                save(conn, rc)
                return
        e["applied"] = True
        save(conn, rc)
    if not e.get("letter_id") and not e.get("letter_tried"):
        e["letter_tried"] = True
        lid = send_letter(conn, pid, sid, e)
        if lid:
            e["letter_id"] = lid
        save(conn, rc)
        if lid:
            from db import bearer
            mid = matter_id(sid, e["year"])
            bearer.hold(conn, mid, "letter", e["chosen"], lid)
            bearer._stamp_matters(conn, lid, [mid])


def letter_facts(conn, e):
    """The facts the head's letter must carry (the model writes the letter, bearer._letter_to_lord /
    word.LETTER_PURPOSES['reeve_choice']): the place, the year, kept or new, and why - plain,
    nothing the choosing does not hold."""
    place = e.get("place") or "the town"
    style = str(e.get("style") or "Reeve").lower()
    new = _name(conn, e.get("chosen"))
    old = _name(conn, e.get("sitting")) if e.get("sitting") != e.get("chosen") else ""
    year = int(e.get("year") or 0)
    if e.get("lord_names"):
        return _letter_facts_named(e, place, style, new, old, year)
    facts = [f"The writer is {new}, the {style} of {place}.",
             f"At Michaelmas of {year} the town of {place} met and chose its {style} for the year."]
    if e.get("kind") == "kept":
        facts.append(f"The town has kept {new}, the writer, as its {style}.")
    elif old:
        facts.append(f"The town has chosen {new}, the writer, as its {style} in place of {old}.")
    else:
        facts.append(f"The town has chosen {new}, the writer, as its {style}.")
    why = e.get("why") or ""
    if e.get("kind") == "new":
        who = old or f"the last {style}"
        years = max(0, (int(e.get("day") or 0) - int(e.get("sitting_since") or 0)) // 365)
        facts.append({
            "dead": f"{who} is dead.",
            "vacant": f"The town had no {style}.",
            "gaoled": f"{who} is held in gaol.",
            "crooked": f"It is known in the town that {who} kept back coin from the render "
                       f"owed to the lord.",
            "long": f"{who} had held the office for {years} years, and the town wished "
                    f"for a change.",
        }.get(why, f"{who} no longer holds the office."))
    facts.append("The choice already stands in the town; it is the lord's to confirm, or to "
                 "overrule by naming another of the place.")
    return facts


def _letter_facts_named(e, place, style, new, old, year):
    """The head's letter from a town WITHOUT the liberty of choosing: it asks the lord to name."""
    facts = [f"The town of {place} holds no charter to choose its own {style}; the lord names it.",
             f"At Michaelmas of {year} the year's office falls due."]
    why = e.get("why") or ""
    who = old or f"the last {style}"
    if e.get("kind") == "kept":
        facts += [f"The writer is {new}, the {style} of {place}.",
                  f"The writer asks the lord to keep him as {style} for the year, or to name another."]
    elif why in ("dead", "vacant"):
        facts += [f"The writer is {new}, whom the lord's steward has set over {place} for the time, "
                  f"the office being empty.",
                  {"dead": f"{who} is dead.", "vacant": f"The town had no {style}."}[why],
                  "The writer asks the lord to confirm him, or to name another."]
    else:
        facts += [f"The writer is {new}, of {place}, whom the townsfolk would see as their {style} "
                  f"in place of {who}.",
                  {"gaoled": f"{who} is held in gaol.",
                   "crooked": f"It is known in the town that {who} kept back coin from the render "
                              f"owed to the lord.",
                   "long": f"{who} has held the office a long while."}.get(
                      why, f"{who} no longer holds the office well."),
                  "The writer asks the lord to name him, or to name another, or to keep the old man. "
                  f"Until the lord names, {who} holds the office."]
    return facts


def send_letter(conn, pid, sid, e):
    """Mint the head's letter to the lord (held, soul-voiced). -> letter id or ''."""
    try:
        from db import bearer
        lid = bearer._letter_to_lord(conn, e["chosen"], pid, "reeve_choice", letter_facts(conn, e))
        return lid or ""
    except Exception as exc:
        print(f"[reeve-choosing] letter not sent ({sid}): {exc}")
        return ""


def lapse_open(conn, rc, day_ord):
    """An open choosing past its day, or whose chosen soul has died, closes: the town's choice
    stands (no penalty). -> how many closed."""
    n = 0
    for sid, e in sorted(rc.items()):
        if not isinstance(e, dict) or e.get("state") != "open":
            continue
        if int(day_ord) > int(e.get("day") or 0) + DUE_DAYS:
            e["state"], e["answered_day"], e["note"] = "lapsed", int(day_ord), "unanswered"
        elif not _alive(conn, e.get("chosen") or ""):
            e["state"], e["answered_day"], e["note"] = "lapsed", int(day_ord), "the chosen died"
        else:
            continue
        n += 1
    return n


def daily_pass(conn, day_ord, events=None):
    """The yearly choosing, on the day tick (tick_engine._run_day_passes_impl). Idempotent per
    (place, year); costs nothing off the season. -> places that chose today."""
    day_ord = int(day_ord)
    year = datetime.date.fromordinal(day_ord).year
    m = michaelmas_ord(year)
    in_window = 0 <= day_ord - m <= WINDOW_DAYS
    mt = _mt()
    rc = load(conn)
    if not rc and not in_window:
        return 0
    pid = mt.player_id(conn)
    if not pid:
        return 0
    chose = 0
    this_year = any(isinstance(e, dict) and int(e.get("year") or 0) == year for e in rc.values())
    if in_window and (day_ord - m <= 3 or not this_year):
        # (after the first days a place lacking its entry is left for next year: the pass does not
        # re-list the county on every one of the thirty days)
        for sid, name, _stype in places(conn, pid):
            try:
                if choose_place(conn, pid, sid, name, m, rc):
                    chose += 1
            except Exception as exc:
                print(f"[reeve-choosing] {sid} skipped: {exc}")
    changed = False
    for sid, e in sorted(rc.items()):
        if isinstance(e, dict) and e.get("state") == "open" \
                and (not e.get("applied") or (not e.get("letter_id") and not e.get("letter_tried"))):
            try:
                finish_entry(conn, pid, sid, e, rc)      # a save cut it short: heal it
            except Exception as exc:
                print(f"[reeve-choosing] {sid} not finished: {exc}")
    if lapse_open(conn, rc, day_ord):
        changed = True
    if changed:
        save(conn, rc)
    return chose


# ------------------------------------------------------------- the matter's card

def _label(conn, pid, cid):
    from db import diplomacy
    return diplomacy.label_of(conn, pid, cid)


def matter_choices(conn, pid, sid, e):
    """The names the lord may put forward when he overrules: [{id, label, enabled, why_not}]. The
    old head kept (Keep X) when the town set aside a living, free man; then the other eligible
    souls of the place (Name X (what)) - never the town's own choice, never the sole innkeeper."""
    chosen, sitting = e.get("chosen") or "", e.get("sitting") or ""
    style = str(e.get("style") or "Reeve").lower()
    out = []
    if e.get("kind") == "new" and sitting and sitting != chosen and _free(conn, sitting):
        nm = _label(conn, pid, sitting)
        out.append({"id": sitting, "label": f"Keep {nm if nm != NO_NAME else f'the old {style}'}",
                    "enabled": True, "why_not": ""})
    seen_what = {}
    for cid, what in candidates(conn, sid, {chosen, sitting}, int(e.get("day") or 0), allow_kin=True):
        if len(out) >= CHOICES_MAX:
            break
        nm = _label(conn, pid, cid)
        if nm == NO_NAME:
            k = seen_what.get(what.lower(), 0) + 1
            seen_what[what.lower()] = k
            label = f"Name the {what.lower()}" + (f" ({k})" if k > 1 else "")
        else:
            label = f"Name {nm} ({what})"
        out.append({"id": cid, "label": label, "enabled": True, "why_not": ""})
    return out


def card_parts(conn, pid, sid, e):
    """The docket card's pieces for an open choosing, or None: {line, lede, about, proposer,
    choices, why_not, place, style}. Fixed narration of the facts."""
    chosen, sitting = e.get("chosen") or "", e.get("sitting") or ""
    if not _alive(conn, chosen):
        return None
    place = e.get("place") or "the town"
    style = str(e.get("style") or "Reeve")
    nm = _label(conn, pid, chosen)
    kept = e.get("kind") == "kept"
    if e.get("lord_names"):
        return _card_named(conn, pid, sid, e, place, style, nm, kept, sitting)
    line = f"The choosing at {place}: {nm} {'kept' if kept else 'chosen'}"
    if kept:
        lede = (f"{place} has kept {nm} as its {style.lower()} for the year. You may confirm it, "
                f"or overrule it by naming another.")
    else:
        old = _label(conn, pid, sitting) if sitting else ""
        why = {"dead": "he is dead", "gaoled": "he is in gaol", "vacant": "it had none",
               "crooked": "the town knows he kept back coin from the render",
               "long": "he had held it long and the town wished a change"
               }.get(e.get("why") or "", "")
        lede = (f"{place} has chosen {nm} as its {style.lower()} for the year"
                + (f" in place of {old}" if old and old != NO_NAME else "")
                + (f" ({why})" if why else "")
                + ". The choice stands already. You may confirm it, or overrule it.")
    about = [chosen] + ([sitting] if sitting and sitting != chosen and _alive(conn, sitting) else [])
    choices = matter_choices(conn, pid, sid, e)
    return {"line": line, "lede": lede, "about": about, "proposer": chosen, "choices": choices,
            "why_not": "" if choices else "There is no one else of the place fit to be named.",
            "place": place, "style": style}


def _card_named(conn, pid, sid, e, place, style, nm, kept, sitting):
    """The card of a town that may not choose: it asks the lord to name its head."""
    chosen = e.get("chosen") or ""
    low = style.lower()
    if kept:
        line = f"{place} asks you to name its {low}: {nm} kept"
        lede = (f"{place} holds no charter to choose its own {low}. {nm}, who holds the office, asks "
                f"you to keep him for the year. You may confirm him, or name another.")
        confirm = "Keep him"
    elif e.get("pending"):
        old = _label(conn, pid, sitting) if sitting else ""
        why = {"gaoled": "he is in gaol", "crooked": "the town knows he kept back coin from the render",
               "long": "he has held it long"}.get(e.get("why") or "", "")
        line = f"{place} asks you to name its {low}: {nm}"
        lede = (f"{place} holds no charter to choose its own {low}; the office is yours to give. The "
                f"townsfolk would have {nm}"
                + (f" in place of {old}" if old and old != NO_NAME else "")
                + (f" ({why})" if why else "")
                + ". Until you name one, " + (f"{old}" if old and old != NO_NAME else "the old head")
                + " holds the office.")
        confirm = "Name him"
    else:
        line = f"{place} needs a {low}: your steward set {nm} over it"
        lede = (f"The office of {low} at {place} was empty, and your steward has set {nm} over the town "
                f"for the time. You may confirm him, or name another.")
        confirm = "Confirm him"
    about = [chosen] + ([sitting] if sitting and sitting != chosen and _alive(conn, sitting) else [])
    choices = matter_choices(conn, pid, sid, e)
    return {"line": line, "lede": lede, "about": about, "proposer": chosen, "choices": choices,
            "why_not": "" if choices else "There is no one else of the place fit to be named.",
            "place": place, "style": style, "confirm_label": confirm,
            "overrule_label": "Name another",
            "cost": "Unanswered, the office stays as it is."}


# -------------------------------------------------------------- the lord's answer

def _fail(reason, **extra):
    out = {"ok": False, "reason": reason, "lines": []}
    out.update(extra)
    return out


def _sync_render_day(conn, sid, new_cid, today):
    """Overruling on the account day itself: render day (db/render_day.py) brings the heads the
    ride's record names, so the record is told of the new head and its day cache cleared."""
    try:
        from db import finance_engine as fe
        from db import render_day
        state = fe._load_state(conn)
        rides = state.get("render_rides") or {}
        if int(rides.get("day") or 0) == int(today):
            t = (rides.get("towns") or {}).get(sid)
            if isinstance(t, dict):
                t["head"] = new_cid
                fe._save_state(conn, state)
        render_day.reset_memo()
    except Exception as exc:
        print(f"[reeve-choosing] render day not told: {exc}")


def _record_overruling(conn, pid, sid, e, now):
    """The PUBLIC deed (actor the lord, victim the town's chosen) and the telling: the written
    souls of the place (and the chosen, when written) are told of it at once, through deeds.learn,
    so each judges the lord by his own values (virtues.judge). -> the deed id or ''."""
    try:
        from db import deeds, render_ride
        year = int(e["year"])
        did = deeds.record(
            conn, "overrule_choice", pid, victim_id=e["chosen"], place_id=sid,
            county_id=render_ride.seat_county(conn, pid), minute=now,
            ref_id=f"choosing_{sid}_{year}", origin="play",
            deed_id=f"deed_overrule_choice_{sid}_{year}")
        if not did:
            return ""
        told = [c for c in written_souls(conn, sid)][:TELL_MAX]
        if e["chosen"] not in told and e["chosen"] in set(_written_among(conn, [e["chosen"]])):
            told.append(e["chosen"])
        for c in told:
            deeds.learn(conn, c, did, "told", now, queue=False)
        return did
    except Exception as exc:
        print(f"[reeve-choosing] overruling deed skipped ({sid}): {exc}")
        return ""


def _written_among(conn, cids):
    return [r[0] for r in _rows(
        conn, "MATCH (c:Character) WHERE c.id IN $ids AND coalesce(c.is_dead, false) = false "
              "AND coalesce(c.is_placeholder, false) = false RETURN c.id ORDER BY c.id",
        {"ids": list(cids)})]


def answer(conn, pid, m, verb, args):
    """The lord's word (matters.act, source 'choosing'): confirm_reeve or overrule_reeve (args
    choice = the soul he names). -> {ok, reason, lines}."""
    from db import bearer, reeves
    ref = m.get("ref") or {}
    sid = str(ref.get("sid") or "")
    rc = load(conn)
    e = rc.get(sid)
    if not isinstance(e, dict) or e.get("state") != "open" \
            or int(e.get("year") or 0) != int(ref.get("year") or -1):
        return _fail("That choosing is already settled.", settled=True)
    chosen = e.get("chosen") or ""
    if not _alive(conn, chosen):
        return _fail("The town's choice is dead; there is nothing to answer.", settled=True)
    mt = _mt()
    today = int(mt._today(conn))
    place = e.get("place") or "the town"
    style = str(e.get("style") or "Reeve").lower()
    mid = matter_id(sid, e["year"])
    if e.get("lord_names"):
        return _answer_named(conn, pid, sid, e, rc, verb, args, today, place, style, mid)
    if verb == "confirm_reeve":
        e["state"], e["answered_day"] = "confirmed", today
        save(conn, rc)
        bearer.release(conn, mid)
        return {"ok": True, "reason": "", "lines": [
            f"You confirm {_label(conn, pid, chosen)} as {style} of {place}."]}
    # overrule_reeve
    choice = str((args or {}).get("choice") or "")
    offered = {c["id"] for c in matter_choices(conn, pid, sid, e)}
    if not choice:
        return _fail("Name the one you would have.")
    if choice not in offered:
        return _fail("That is not one the town can name.")
    if choice == (e.get("sitting") or ""):
        # the old head kept: his own tenure and his own kind return (not the lord's appointee)
        got = reeves.set_reeve(conn, sid, choice, kind=e.get("sitting_kind") or "reeve",
                               day_ord=int(e.get("sitting_since") or today))
    else:
        got = reeves.set_reeve(conn, sid, choice, kind="lord", day_ord=today)
    if got is None:
        return _fail("He cannot be named now.")
    e["state"], e["answered_day"], e["final"] = "overruled", today, choice
    save(conn, rc)
    now = _now_abs(conn)
    _record_overruling(conn, pid, sid, e, now)
    try:
        from db import name_knowledge
        name_knowledge.ensure_knows_name(conn, pid, choice, "told", now)
    except Exception as exc:
        print(f"[reeve-choosing] name not taught: {exc}")
    _sync_render_day(conn, sid, choice, today)
    bearer.release(conn, mid)
    return {"ok": True, "reason": "", "lines": [
        f"You overrule the town: {_label(conn, pid, choice)} will be {style} of {place}."]}


def _answer_named(conn, pid, sid, e, rc, verb, args, today, place, style, mid):
    """The lord's word where the town may not choose: HE names. Nobody's choice is set aside, so no
    overruling is recorded."""
    from db import bearer, reeves
    chosen, sitting = e.get("chosen") or "", e.get("sitting") or ""
    if verb == "confirm_reeve":
        if e.get("pending"):
            if reeves.set_reeve(conn, sid, chosen, kind="lord", day_ord=today) is None:
                return _fail("He cannot be named now.")
            _sync_render_day(conn, sid, chosen, today)
            e["pending"] = False
            line = f"You name {_label(conn, pid, chosen)} {style} of {place}."
        else:
            line = f"You confirm {_label(conn, pid, chosen)} as {style} of {place}."
        e["state"], e["answered_day"], e["final"] = "confirmed", today, chosen
        save(conn, rc)
        bearer.release(conn, mid)
        return {"ok": True, "reason": "", "lines": [line]}
    choice = str((args or {}).get("choice") or "")
    offered = {c["id"] for c in matter_choices(conn, pid, sid, e)}
    if not choice:
        return _fail("Name the one you would have.")
    if choice not in offered:
        return _fail("That is not one the town can name.")
    if choice == sitting and e.get("pending"):
        line = f"You keep {_label(conn, pid, choice)} as {style} of {place}."    # nothing moves
    else:
        if reeves.set_reeve(conn, sid, choice, kind="lord", day_ord=today) is None:
            return _fail("He cannot be named now.")
        _sync_render_day(conn, sid, choice, today)
        line = f"You name {_label(conn, pid, choice)} {style} of {place}."
    e["pending"] = False
    e["state"], e["answered_day"], e["final"] = "overruled", today, choice
    save(conn, rc)
    try:
        from db import name_knowledge
        name_knowledge.ensure_knows_name(conn, pid, choice, "told", _now_abs(conn))
    except Exception as exc:
        print(f"[reeve-choosing] name not taught: {exc}")
    bearer.release(conn, mid)
    return {"ok": True, "reason": "", "lines": [line]}


# ------------------------------------------------- the lord learns of it in person

def hear_in_person(conn, members):
    """A head of a place (the chosen, or the sitting one he replaced) stands before the lord in a
    talk: he has told it by his own mouth, so the card held for his unopened letter joins the
    docket (bearer.release teaches the names)."""
    from db import bearer
    members = set(members or ())
    if not members:
        return 0
    n = 0
    for sid, e in open_entries(conn):
        if not (members & {e.get("chosen") or "", e.get("sitting") or ""}):
            continue
        mid = matter_id(sid, e["year"])
        if bearer.is_held(conn, mid):
            if bearer.release(conn, mid):
                n += 1
    return n


def teach_names(conn, mid):
    """The letter named the head the town chose and the one it set aside: the lord, having read
    it (bearer.release / release_letter), now knows both names ('told'; never HAS_MET)."""
    try:
        parts = str(mid).split(":")
        if len(parts) < 3:
            return 0
        sid, year = ":".join(parts[1:-1]), int(parts[-1])
        e = entry_of(conn, sid)
        if not e or int(e.get("year") or 0) != year:
            return 0
        from db import name_knowledge
        pid = _mt().player_id(conn)
        now = _now_abs(conn)
        n = 0
        for cid in (e.get("chosen"), e.get("sitting")):
            if cid and pid and name_knowledge.ensure_knows_name(conn, pid, cid, "told", now):
                n += 1
        return n
    except Exception as exc:
        print(f"[reeve-choosing] names not taught: {exc}")
        return 0
