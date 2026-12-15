"""life_deeds.py - Past as Deeds D3: LIVE MINTING AT THE SEAMS (plan 4i, R5-R10).

The one door for the deeds the living world has always lived through and never
recorded: a natural death, a birth, a stillbirth or miscarriage, a betrothal and
a wedding, a funeral, a feast, a naming, a title changing hands, a succession,
an alliance sworn or broken, a Span's hunt, an affair's end.

LAWS THIS MODULE KEEPS
* POST-COMMIT ONLY. deeds.record may run `ensure_schema` DDL, and Kuzu DDL
  auto-commits an open transaction (law 4; titles.py:9 forbids deeds.record in
  peace and death transactions). Every public helper is called by its seam
  AFTER the transaction closed, and none of them opens one.
* NEVER RAISES. A failed deed must not break the death, the birth or the peace
  that earned it: each helper catches, prints and returns None.
* THE ACTOR IS THE CATALOGUE'S FIRST ROLE (deed_kinds_new). `deeds.record`
  gives the actor the 'actor' edge; every OTHER party rides `roles=` under its
  catalogue name (mother/father/child, groom/bride, deceased...). The actor is
  not repeated under its own name: deeds_of lists one row per edge.
* NO REGARD FOR NOTHING: knowers of a kind whose catalogue `regard` is empty
  are learned with feel=False, queue=False (they hold a fact, not a feeling);
  a kind with a regard rule (alliance_broken, betrothal_broken) lets learn()
  react. Nothing here ever queues a witness turn.
* THE PLAYER IS TOLD BY THE OLD PATHS. Deaths and births reach the lord through
  death_narrative / word.py exactly as before; the player is never added to a
  knower set computed here, and never listed under a role that would tell him
  something he has not heard (PLAYER_UNKNOWING). He is a party only where he
  could not fail to know: the mother, the groom, the bride, the heir, a ruler.
* Kuzu law 10: every string written is a string, never None.
"""
import datetime
import zlib

from db import deed_catalog
from db import deeds
from db import pass_memo

# Household and kin lists are capped so a great hall's funeral is one bounded
# burst of writes, never a world scan.
KNOWER_CAP = 60

# Roles the player must not be listed under unless he is the one who lived it:
# a father not yet told, a child he never met, a corpse's circle, a guest.
PLAYER_UNKNOWING = frozenset({
    "father", "child", "deceased", "mourner", "chief_mourner", "officiant",
    "guest", "parent", "jilted", "jilter"})

SIGHTED_VIA = "saw"          # attendees of a rite saw it
HEARD_VIA = "told"           # everyone else was told

# Family and succession milestones that reach the lord at mint only if he
# stands in the deed's fort/place, else by word (W8a).
AWAY_KINDS = ("widowed", "birth", "stillbirth", "miscarriage", "succession",
              "investiture", "naming")

# Marriage under strain P4: the endings of a bond (marriage_end's deed kinds). When the PLAYER is a party
# and NOT the one who ended it, he does not "just know" - not even under his own roof: the one who ended
# it tells him to his face (the household word walks her up), or a letter / the steward's word reaches
# him away. A soul who ends it by his OWN chip is the actor and knows at once.
PARTNER_AWAY_KINDS = ("divorce", "repudiation", "annulment", "khul", "concubine_put_aside")


# --------------------------------------------------------------------------
# small plumbing
# --------------------------------------------------------------------------

def _rows(conn, q, p=None):
    res = conn.execute(q, p or {})
    out = []
    while res.has_next():
        out.append(res.get_next())
    return out


def _one(conn, q, p=None):
    r = _rows(conn, q, p)
    return r[0] if r else None


def _h(key):
    return deeds.h(key)


def _pair_key(a, b):
    return "|".join(sorted((a or "", b or "")))


def _player(conn):
    try:
        from db import word
        return word.player_id(conn) or ""
    except Exception:
        return ""


def _minute_of(day, hour=12):
    """A date / ordinal day -> an abs minute at `hour`."""
    if isinstance(day, datetime.date):
        day = day.toordinal()
    return int(day) * 1440 + int(hour) * 60


def _clean_facts(*facts):
    out = []
    for f in facts:
        f = str(f or "").replace(",", " ").strip()
        if f:
            out.append(f)
    return out


def _spec(kind):
    return deed_catalog.CATALOG.get(kind)


# Pass memo (db/pass_memo.py): the location tree (CONTAINS, a location's type) is read-only in a
# pass in all but rare world events, so a place's fort is read once between such writes.
@pass_memo.memo("ld.home_fort", r"CONTAINS|\btype\b|LocationNode")
def home_fort(conn, loc_id):
    """The Fortification a location sits under (CONTAINS climbed, law 3), or ''.
    Deliberately NOT household_generator._fort_around: that one falls back to
    an arbitrary fort of the county, and a death on a road or in a village
    must not become news to a stranger's kitchen."""
    loc = loc_id or ""
    if not loc:
        return ""
    from db import word as _word
    tree = _word.loc_tree(conn)
    if tree is not None:
        parents_of, _, type_of = tree
        for _hop in range(6):
            if not loc or loc not in type_of:
                return ""
            if type_of[loc] == "Fortification":
                return loc
            ps = parents_of.get(loc)
            loc = ps[0] if ps else ""
        return ""
    for _hop in range(6):
        if not loc:
            return ""
        row = _one(conn, "MATCH (l:LocationNode {id: $id}) RETURN l.type",
                   {"id": loc})
        if not row:
            return ""
        if row[0] == "Fortification":
            return loc
        parent = _one(conn,
                      "MATCH (p:LocationNode)-[:CONTAINS]->"
                      "(l:LocationNode {id: $id}) RETURN p.id "
                      "ORDER BY p.id LIMIT 1", {"id": loc})
        loc = parent[0] if parent else ""
    return ""


@pass_memo.snapshot("ld.loc_all", r"LOCATED_IN")
def _loc_all(conn):
    out = {}
    for cid, lid in _rows(conn, "MATCH (c:Character)-[:LOCATED_IN]->(l:LocationNode) RETURN c.id, l.id"):
        if cid and lid:
            prev = out.get(cid)
            if prev is None or lid < prev:
                out[cid] = lid
    return out


@pass_memo.memo("ld.location_of", r"LOCATED_IN")
def location_of(conn, cid):
    if not cid:
        return ""
    snap = _loc_all(conn)
    if snap is not None:
        return snap.get(cid, "")
    row = _one(conn, "MATCH (c:Character {id: $id})-[:LOCATED_IN]->"
                     "(l:LocationNode) RETURN l.id ORDER BY l.id LIMIT 1",
               {"id": cid})
    return row[0] if row else ""


@pass_memo.memo("ld.household", r"LOCATED_IN|CONTAINS|LocationNode|\btype\b|is_dead|\broles\b")
def household(conn, fort_id):
    """Living souls housed under the fort's roof (the player excluded)."""
    if not fort_id:
        return []
    try:
        from db.roster import fort_roster
        recs = fort_roster(conn, fort_id, exclude_player=True, deep=True)
    except Exception as exc:
        print(f"[life_deeds] household of {fort_id} skipped: {exc}")
        return []
    return sorted({r["id"] for r in recs if r.get("id")})


def kin_circle(conn, cid):
    """Living close kin (parents, children, siblings, grandchildren), self out."""
    if not cid:
        return []
    try:
        from db import kin
        return sorted(kin.close_kin(conn, cid, include_self=False))
    except Exception as exc:
        print(f"[life_deeds] kin of {cid} skipped: {exc}")
        return []


def spouses_of(conn, cid):
    out = {r[0] for r in _rows(
        conn, "MATCH (c:Character {id: $id})-[:MARRIED_TO]-(s:Character) "
              "WHERE coalesce(s.is_dead, false) = false RETURN DISTINCT s.id",
        {"id": cid})}
    return sorted(out)


def _alive(conn, cid):
    row = _one(conn, "MATCH (c:Character {id: $id}) "
                     "RETURN coalesce(c.is_dead, false)", {"id": cid})
    return bool(row) and not row[0]


def parents_bound(conn, m_cid, f_cid):
    """Are the child's parents openly bound - MARRIED_TO or CONCUBINE_OF each
    other? Only then is the father a party to the birth (a bastard's father is
    NEVER a party on a public deed)."""
    if not m_cid or not f_cid:
        return False
    if _one(conn, "MATCH (a:Character {id: $a})-[r:MARRIED_TO]-"
                  "(b:Character {id: $b}) RETURN r LIMIT 1",
            {"a": m_cid, "b": f_cid}):
        return True
    try:
        return bool(_one(
            conn, "MATCH (a:Character {id: $a})-[r:CONCUBINE_OF]-"
                  "(b:Character {id: $b}) RETURN r LIMIT 1",
            {"a": m_cid, "b": f_cid}))
    except Exception:
        return False        # a world with no CONCUBINE_OF table


def _clean_roles(conn, roles, allow=()):
    """roles {cid: role} without empty ids and without the player where he
    would be told something by a bare INVOLVED_IN edge (unless `allow`)."""
    pid = _player(conn)
    out = {}
    for cid, role in (roles or {}).items():
        if not cid:
            continue
        if cid == pid and role in PLAYER_UNKNOWING and cid not in allow:
            continue
        out[cid] = role
    return out


def know(conn, did, cids, minute, via=HEARD_VIA, kind="", *, allow=(),
         cap=KNOWER_CAP, feel=None, sctx=None):
    """Everyone in `cids` (ORDER KEPT: kin first, then the household) learns
    deed `did`. The player is skipped unless named in `allow`. Returns the
    number newly told. Every new knower takes a stance (deeds.learn); one
    stance context (`sctx`) serves the whole burst, so the deed, its cast and
    its subjects' circles are read once - never per knower."""
    if not did:
        return 0
    spec = _spec(kind)
    if feel is None:
        # A regard kind moves hearts as it always has; a kind that only says
        # something about CHARACTER (a feast, a battle, vows) is felt for
        # esteem alone (esteem-flags, B1) - feel="esteem" keeps react()'s old
        # stake lanes exactly as they were for it.
        from db import virtues
        if spec and spec.regard:
            feel = True
        elif kind in virtues.DEED_VIRTUES_LIVE or kind == "pregnancy":
            feel = "esteem"
        else:
            feel = False
    if sctx is None:
        sctx = {}
    pid = sctx["pid"] if "pid" in sctx else _player(conn)
    sctx["pid"] = pid or ""             # the stance reads it, never per knower
    seen, targets = set(), []
    for c in cids or ():
        if not c or c in seen:
            continue
        seen.add(c)
        if c == pid and c not in allow:
            continue
        targets.append(c)
        if len(targets) >= cap:
            break
    if not targets:
        return 0
    try:
        return deeds.learn_batch(conn, targets, did, via, minute, feel=feel,
                                 queue=False, sctx=sctx)
    except Exception as exc:
        print(f"[life_deeds] learn {did} skipped: {exc}")
        return 0


def _set_end(conn, did, end_minute):
    if did and end_minute:
        conn.execute("MATCH (d:Deed {id: $d}) SET d.end_minute = $m",
                     {"d": did, "m": int(end_minute)})


def _player_present(conn, pid, fort_id="", place_id=""):
    """Does the player `pid` stand in the same fort/place as the deed?
    If the deed has neither fort_id nor place_id, he counts as NOT present."""
    if not pid or (not fort_id and not place_id):
        return False
    p_loc = location_of(conn, pid)
    if not p_loc:
        try:
            from db import word
            p_loc = (word._locations() or {}).get(pid) or ""
        except Exception:
            p_loc = ""
    if not p_loc:
        return False
    d_fort = fort_id or (home_fort(conn, place_id) if place_id else "")
    p_fort = home_fort(conn, p_loc)
    if d_fort:
        return bool(p_fort and p_fort == d_fort)
    try:
        from db import word
        d_place = word.place_of(conn, place_id) or place_id
        p_place = word.place_of(conn, p_loc) or p_loc
    except Exception:
        d_place, p_place = place_id, p_loc
    return bool(d_place and p_place == d_place)


def _send_away_word(conn, pid, kind, did, actor, roles, parties, minute):
    """Queue ONE household word from the lord's steward carrying `deed_id=did`
    when the lord was withheld in `mint` because he stood away from the deed.
    `widowed` sends no word here: the spouse's death travels via
    `death_narrative._send_death_word` and `word._learn_reported_deed` teaches
    `deed_widowed_*` when that death report lands."""
    if kind == "widowed" or not pid or not did:
        return
    try:
        from db import post_engine as pe, word
        seat = word.seat_of(conn, pid) or ""
        stw = word.steward_of(conn, seat) if seat else None
        fact = (" ".join(pe.made_known_lines(conn, {"deed_ids": [did]}, pid))
                or (deeds.get(conn, did) or {}).get("text") or kind)
        subjects = []
        for s in [actor, *(roles or {}).keys(), *(parties or ())]:
            if s and s != pid and s not in subjects:
                subjects.append(s)
        word.send_word(
            conn,
            facts=[fact],
            subjects=subjects,
            origin_id=seat,
            scope=word.HOUSEHOLD,
            kind=kind,
            bearer=stw,
            at_minute=int(minute),
            deed_id=did,
        )
    except Exception as exc:
        print(f"[life_deeds] away word {kind} skipped: {exc}")


def _send_partner_word(conn, pid, kind, did, actor, parties, place_id, minute):
    """The word of a bond ended by the OTHER party (PARTNER_AWAY_KINDS), through the one word door: scope
    'auto' (told at his seat when it happened there, else a letter from a tie), the soul who ended it the
    preferred bearer (in his keep she walks up and tells him; her words are the opening writer's, never
    this code's), room_id = where she stood (a lord in that very room saw it himself). The fact is the
    deed's own neutral sentence. Never raises."""
    if not pid or not did:
        return
    try:
        from db import post_engine as pe, word
        fact = (" ".join(pe.made_known_lines(conn, {"deed_ids": [did]}, pid))
                or (deeds.get(conn, did) or {}).get("text") or kind)
        subjects = []
        for s in [actor, *(parties or ())]:
            if s and s != pid and s not in subjects:
                subjects.append(s)
        room = location_of(conn, actor) or ""
        word.send_word(
            conn,
            facts=[fact],
            subjects=subjects,
            origin_id=room or place_id or "",
            scope="auto",
            kind=kind,
            bearer=actor if actor != pid else None,
            # far from his seat the one who ended it writes herself (word.far_sender finds a tie only through
            # kin and regard, and a bond just cut leaves none: without this nobody would ever tell him)
            sender=actor if word._can_write(conn, actor, pid, int(minute)) else None,
            at_minute=int(minute),
            room_id=room or None,
            deed_id=did,
        )
    except Exception as exc:
        print(f"[life_deeds] partner word {kind} skipped: {exc}")


def mint(conn, kind, actor, *, minute, deed_id, roles=None, parties=(),
         knowers=(), place_id="", fort_id="", facts=(), ref_id="",
         ongoing=False, end_minute=0, via=HEARD_VIA, allow_player=(),
         feel=None, also=(), preset=None):
    """Record one life deed and tell its knowers. Parties learn first-hand
    ('did'); `knowers` are told. Returns the deed id or None. Never raises.
    `also`: extra (cid, role) edges a `roles` dict cannot hold - a soul in
    two roles (a bride who arranged her own match) - written with the rest
    before anyone learns the deed.
    ONLY `parties` learn first-hand (deed reactions P1 fix): record() is told
    not to teach the doers itself, so the dead whose death or funeral it is
    and a newborn at its naming (the actor, never a party) learn nothing, and
    every party learns under ONE stance context that already holds the whole
    cast. `preset` {cid: (stance, why)} (deed reactions P3): views already
    taken of the contract this deed seals - deeds._learn writes them in
    place of the rules decider's."""
    try:
        pid = _player(conn)
        sctx = {"pid": pid or ""}      # the player, read once for the burst
        if preset:
            sctx["preset"] = dict(preset)
        did = deeds.record(
            conn, kind, actor or "", roles=_clean_roles(conn, roles, allow_player),
            place_id=place_id or "", fort_id=fort_id or "", minute=int(minute),
            facts=_clean_facts(*facts), origin="play", crime_key="",
            deed_id=deed_id, ref_id=ref_id or "", ongoing=bool(ongoing),
            teach_doers=False,
            also=[(c, r) for c, r in (also or ()) if c and r], sctx=sctx)
        if not did:
            return None
        _set_end(conn, did, end_minute)
        first = [p for p in parties if p and (p != pid or p in allow_player
                                              or p == actor)]
        know_allow = allow_player
        away_withheld = False
        if kind in AWAY_KINDS and pid and (
            pid in first
            or (pid in (knowers or ()) and pid in (allow_player or ()))
        ):
            # widowed: never at mint, even under his roof (user, 10-27: "what
            # if someone is secretly murdered?") - it rides the death's own
            # word (death_narrative._news_minute: a spouse is always news),
            # so it can never run ahead of the news of the death
            if kind == "widowed" or not _player_present(
                    conn, pid, fort_id, place_id):
                first = [p for p in first if p != pid]
                know_allow = tuple(a for a in (allow_player or ()) if a != pid)
                away_withheld = True
        partner_withheld = False
        if kind in PARTNER_AWAY_KINDS and pid and pid != actor and (
            pid in first
            or (pid in (knowers or ()) and pid in (allow_player or ()))
        ):
            # the other party ended the bond: the player is told, never taught at mint
            first = [p for p in first if p != pid]
            know_allow = tuple(a for a in (allow_player or ()) if a != pid)
            partner_withheld = True
        if len(first) > 1:
            deeds.learn_batch(conn, first, did, "did", minute, feel=False,
                              queue=False, sctx=sctx)
        else:
            for p in first:
                deeds.learn(conn, p, did, "did", minute, feel=False,
                            queue=False, sctx=sctx)
        know(conn, did, knowers, minute, via, kind, allow=know_allow,
             feel=feel, sctx=sctx)
        if away_withheld:
            _send_away_word(conn, pid, kind, did, actor, roles, parties, minute)
        if partner_withheld:
            _send_partner_word(conn, pid, kind, did, actor, parties, place_id, minute)
        return did
    except Exception as exc:
        print(f"[life_deeds] mint {kind} skipped: {exc}")
        return None


def _title_name(conn, tid):
    row = _one(conn, "MATCH (t:TitleNode {id: $id}) RETURN t.name", {"id": tid})
    return (row[0] if row and row[0] else "") or ""


# --------------------------------------------------------------------------
# R6 / R5: deaths and successions
# --------------------------------------------------------------------------

def natural_kind(cause):
    """The death kind for a cause deeds.record_death does NOT record, else
    None (a killing, an execution, a duel are already murder / lawful_kill /
    duel_slaying and converge on deeds.death_id)."""
    if (cause or "") in deeds.DEATH_KINDS:
        return None
    if cause == "childbirth":
        return "death_childbirth"
    if cause == "war":
        return "death_war"
    return "death_natural"


def on_death(conn, cid, cause, minute, *, place_id="", successions=(),
             spouses=(), killer_id=""):
    """death_engine.kill's door - AFTER its COMMIT. `place_id` is the room
    read BEFORE kill severed LOCATED_IN (R6). Mints the natural / childbed /
    war death, then the succession deeds, then closes the dead's open affairs
    (silently: death needs no affair_ended). Returns {death, succession: [...],
    investiture: [...]} for the probe; never raises."""
    out = {"death": None, "succession": [], "investiture": [], "widowed": []}
    try:
        minute = int(minute)
        fort = home_fort(conn, place_id)
        circle = (list(spouses or ()) + _widowed(conn, cid)
                  + kin_circle(conn, cid))
        crowd = household(conn, fort)
        kind = natural_kind(cause)
        if kind:
            roles = {}
            facts = [f"what:{cause}"]
            if kind == "death_childbirth":
                day = minute // 1440
                for kid in _rows(
                        conn, "MATCH (p:Character {id: $id})-[:IS_PARENT_OF]->"
                              "(k:Character) WHERE k.dob = $d RETURN k.id "
                              "ORDER BY k.id",
                        {"id": cid, "d": datetime.date.fromordinal(day)}):
                    roles[kid[0]] = "child"
            out["death"] = mint(
                conn, kind, cid, minute=minute, deed_id=deeds.death_id(cid),
                roles=roles, place_id=place_id, fort_id=fort, facts=facts,
                knowers=[c for c in circle + crowd if c != cid])
        # Each living MARRIED spouse is widowed - the `spouses` list death_engine
        # read, never the WIDOW_OF edges (those cover concubines too).
        out["widowed"] = [
            mint(conn, "widowed", w, minute=minute,
                 deed_id=f"deed_widowed_{_h(w + '|' + cid)}",
                 roles={cid: "deceased"}, parties=[w], place_id=place_id,
                 fort_id=fort, allow_player=(w, cid),
                 knowers=[c for c in circle + crowd if c not in (w, cid)])
            for w in sorted(set(spouses or ())) if w and w != cid]
        out["succession"], out["investiture"] = _mint_successions(
            conn, cid, minute, successions, place_id, fort, circle, crowd)
        close_affairs_of(conn, cid, minute, mint=False)
    except Exception as exc:
        print(f"[life_deeds] on_death {cid} skipped: {exc}")
    return out


def ransom_paid(conn, payer, captive, pence, day):
    """dungeon.settle_ransom: whoever paid the captive's price (a lord from his
    purse, a house chest through its ruler) did him a service he remembers.
    The payer lived it ('did'); the captive is TOLD, with feeling - the 'glad
    captive' regard. Nothing when the captive paid his own way. One deed per
    (payer, captive, day)."""
    try:
        if not payer or not captive or payer == captive:
            return None
        from db.finance_model import fmt_lsd as _fmt_lsd   # '£2 4s 2d', no comma
        minute = _minute_of(day)
        return mint(
            conn, "ransom_paid", payer, minute=minute,
            deed_id=f"deed_ransom_paid_{_h(f'{payer}|{captive}|{int(minute)}')}",
            roles={captive: "captive"}, parties=[payer], knowers=[captive],
            place_id=location_of(conn, payer),
            facts=[f"what:{_fmt_lsd(int(pence))}"] if pence else (),
            allow_player=(payer, captive))
    except Exception as exc:
        print(f"[life_deeds] ransom_paid skipped: {exc}")
        return None


def _court_of(conn, cid):
    """(place, fort, household) of `cid`'s roof - the default spread of a public
    deed of his: the household of the fort he stands in."""
    place = location_of(conn, cid)
    fort = home_fort(conn, place)
    return place, fort, household(conn, fort)


def _day_of(day):
    return day.toordinal() if isinstance(day, datetime.date) else int(day)


def relief_id(heir, liege, day, forgiven=False):
    """The deed id of a relief (paid or forgiven) on `day`: a replay mints once."""
    kind = "relief_forgiven" if forgiven else "relief_paid"
    return f"deed_{kind}_{_h(f'{heir}|{liege}|{_day_of(day)}')}"


def relief(conn, heir, liege, pence, forgiven, day):
    """feudal_dues.levy_relief / forgive_relief: an heir paid his liege the
    relief on an inheritance (public; the heir lived it, the liege is told), or
    the liege forgave it (private; the liege lived it, the heir is told, with
    feeling - the 'glad heir' regard). The player is never TOLD at mint
    (allow_player left empty): his steward's word carries it, deed_id on it."""
    try:
        if not heir or not liege or heir == liege:
            return None
        from db.finance_model import fmt_lsd as _fmt_lsd
        minute = _minute_of(day)
        did = relief_id(heir, liege, day, forgiven)
        if forgiven:
            place, fort, _court = _court_of(conn, liege)
            return mint(
                conn, "relief_forgiven", liege, minute=minute, deed_id=did,
                roles={heir: "heir"}, parties=[liege], place_id=place,
                fort_id=fort, knowers=[heir] + kin_circle(conn, heir))
        if not pence or int(pence) <= 0:
            return None
        place, fort, court = _court_of(conn, heir)
        return mint(
            conn, "relief_paid", heir, minute=minute, deed_id=did,
            roles={liege: "liege"}, parties=[heir], place_id=place, fort_id=fort,
            knowers=[liege] + kin_circle(conn, heir) + court,
            facts=[f"what:{_fmt_lsd(int(pence))}"])
    except Exception as exc:
        print(f"[life_deeds] relief skipped: {exc}")
        return None


def aid_asked(conn, lord, occasion_noun, day, askers=()):
    """feudal_dues.ask_aid, only when coin was actually asked: `lord` asked the
    customary aid. Public: his household, his kin and `askers` (the vassals and
    household members who were asked) are told. One deed per (lord, occasion, day)."""
    try:
        if not lord:
            return None
        minute = _minute_of(day)
        place, fort, court = _court_of(conn, lord)
        return mint(
            conn, "aid_asked", lord, minute=minute,
            deed_id=f"deed_aid_asked_{_h(f'{lord}|{occasion_noun}|{int(minute)}')}",
            parties=[lord], place_id=place, fort_id=fort,
            knowers=[c for c in list(askers or ()) + kin_circle(conn, lord) + court
                     if c and c != lord],
            facts=[f"what:{occasion_noun}"] if occasion_noun else ())
    except Exception as exc:
        print(f"[life_deeds] aid_asked skipped: {exc}")
        return None


def subsidy_levied(conn, king, cause_noun, day, cause_key=""):
    """subsidy.ask, once per cause (the cause id keys the deed): the king levied
    a subsidy. Public: his household and kin are told; the realm hears by word."""
    try:
        if not king:
            return None
        minute = _minute_of(day)
        place, fort, court = _court_of(conn, king)
        return mint(
            conn, "subsidy_levied", king, minute=minute,
            deed_id=f"deed_subsidy_levied_{_h(f'{king}|{cause_key or cause_noun}')}",
            parties=[king], place_id=place, fort_id=fort,
            knowers=[c for c in kin_circle(conn, king) + court if c != king],
            facts=[f"what:{cause_noun}"] if cause_noun else ())
    except Exception as exc:
        print(f"[life_deeds] subsidy_levied skipped: {exc}")
        return None


def left_service_id(cid, lord, day):
    return f"deed_left_service_{_h(f'{cid}|{lord}|{_day_of(day)}')}"


def left_service(conn, cid, lord, why_noun, day):
    """seekers.leave_service (never a knight: knights.leave_unpaid mints
    `left_unpaid`): `cid` left `lord`'s service. Private: the lord and his
    household are told. The player-lord is not taught at mint - his steward's
    word carries it (deed_id on it)."""
    try:
        if not cid or not lord or cid == lord:
            return None
        minute = _minute_of(day)
        place, fort, court = _court_of(conn, lord)
        return mint(
            conn, "left_service", cid, minute=minute,
            deed_id=left_service_id(cid, lord, day),
            roles={lord: "lord"}, parties=[cid], place_id=place, fort_id=fort,
            knowers=[lord] + [c for c in court if c != cid],
            facts=[f"what:{why_noun}"] if why_noun else ())
    except Exception as exc:
        print(f"[life_deeds] left_service skipped: {exc}")
        return None


def tell_player(conn, kind, facts, origin_id, *, deed_id=None, bearer=None,
                sender=None, scope="auto", subjects=()):
    """An in-world notice to the player (user rule: no omniscient toasts): the
    news goes through word.send_word - his steward or a letter voices it in the
    model's words; `facts` are DATA (word.tok name slots). Never raises."""
    try:
        from db import word
        return word.send_word(
            conn, facts=list(facts), subjects=list(subjects), origin_id=origin_id,
            scope=scope, kind=kind, bearer=bearer, sender=sender,
            deed_id=deed_id or None)
    except Exception as exc:
        print(f"[life_deeds] word of {kind} skipped: {exc}")
        return None


def _widowed(conn, cid):
    try:
        return sorted({r[0] for r in _rows(
            conn, "MATCH (s:Character)-[:WIDOW_OF]->(c:Character {id: $id}) "
                  "WHERE coalesce(s.is_dead, false) = false RETURN s.id",
            {"id": cid})})
    except Exception:
        return []


_TIER_RANK = {"Count": 1, "Duke": 2, "King": 3, "Emperor": 4}


def _mint_successions(conn, dead, minute, successions, place_id, fort, circle,
                      crowd):
    """R5: kill's succession events -> one `succession` deed per title that
    changed hands and ONE `investiture` per heir (his highest seat)."""
    succ_ids, inv_ids = [], []
    best = {}
    for s in successions or ():
        heir = s.get("successor_id") or ""
        if not heir:
            continue
        tid = s.get("title_id") or ""
        what = s.get("title_name") or _title_name(conn, tid)
        sid = mint(
            conn, "succession", heir, minute=minute,
            deed_id=f"deed_succession_{_h(f'{dead}|{tid}|{heir}')}",
            roles={dead: "deceased"}, parties=[heir],
            place_id=place_id, fort_id=fort,
            facts=[f"what:{what}", f"via:{s.get('via') or 'blood'}",
                   f"tier:{s.get('tier') or ''}"],
            knowers=[c for c in circle + crowd + kin_circle(conn, heir)
                     if c not in (dead, heir)])
        if sid:
            succ_ids.append(sid)
        rank = _TIER_RANK.get(s.get("tier") or "", 0)
        if heir not in best or rank > best[heir][0]:
            best[heir] = (rank, tid, what)
    for heir, (_rank, tid, what) in sorted(best.items()):
        iid = mint(
            conn, "investiture", heir, minute=minute + 24 * 60,
            deed_id=f"deed_investiture_{_h(f'{dead}|{tid}|{heir}')}",
            roles={dead: "deceased"}, parties=[heir],
            place_id=place_id, fort_id=fort, facts=[f"what:{what}"],
            knowers=[c for c in circle + crowd if c not in (dead, heir)])
        if iid:
            inv_ids.append(iid)
        try:
            from db import name_knowledge
            name_knowledge.station_names_for(conn, [heir], int(minute))
        except Exception as exc:
            print(f"[life_deeds] station_names_for {heir} skipped: {exc}")
    return succ_ids, inv_ids


# --------------------------------------------------------------------------
# R7: births, stillbirths, miscarriages
# --------------------------------------------------------------------------

def _birth_circle(conn, mother, father, child="", legit=False):
    """kin first, then the mother's household. A bastard's father is no party
    and is never added to the circle by name."""
    place = location_of(conn, mother)
    fort = home_fort(conn, place)
    kin = kin_circle(conn, mother)
    if legit and father:
        kin = kin_circle(conn, father) + kin + spouses_of(conn, mother)
    crowd = household(conn, fort)
    drop = {mother, child}
    if not legit:
        drop.add(father or "")
    return place, fort, [c for c in kin + crowd if c and c not in drop]


def on_pregnancy_shows(conn, mother, legal_father, since_ord, day_ord):
    """lifecycle_engine daily pass: a living pregnancy reaches SHOWS_MONTHS.
    Public: the mother's kin, spouses and household see her belly ('saw').
    Returns the deed id or None."""
    try:
        if not mother or since_ord is None:
            return None
        if hasattr(since_ord, "toordinal"):
            since_ord = since_ord.toordinal()
        deeds.configure(conn)
        did = f"deed_preg_{mother}_{since_ord}"
        if _one(conn, "MATCH (d:Deed {id: $id}) RETURN d.id", {"id": did}):
            return did
        legit = parents_bound(conn, mother, legal_father)
        place, fort, circle = _birth_circle(conn, mother, legal_father, "", legit)
        if not legit:
            for s in spouses_of(conn, mother):
                if s and s != mother and s not in circle:
                    circle.insert(0, s)
        roles = {legal_father: "father"} if legit else {}
        facts = ("wed",) if legal_father else ("unwed",)
        return mint(
            conn, "pregnancy", mother, minute=_minute_of(day_ord, 4),
            deed_id=did, roles=roles,
            parties=[mother] + ([legal_father] if legit else []),
            place_id=place, fort_id=fort, facts=facts, knowers=circle,
            via=SIGHTED_VIA, allow_player=(legal_father,) if legit else (),
            feel="esteem" if not legal_father else False)
    except Exception as exc:
        print(f"[life_deeds] on_pregnancy_shows {mother} skipped: {exc}")
        return None


def on_birth(conn, mother, father, child, day_ord):
    """lifecycle_engine._give_birth: a child exists. Public: the mother's kin
    and household learn. Returns the deed id."""
    try:
        legit = parents_bound(conn, mother, father)
        place, fort, circle = _birth_circle(conn, mother, father, child, legit)
        roles = {child: "child"}
        if legit:
            roles[father] = "father"
        minute = _minute_of(day_ord, 4)
        return mint(
            conn, "birth", mother, minute=minute,
            deed_id=f"deed_birth_{child}", roles=roles,
            parties=[mother] + ([father] if legit else []),
            place_id=place, fort_id=fort, knowers=circle,
            ref_id=child, allow_player=(father,) if legit else ())
    except Exception as exc:
        print(f"[life_deeds] on_birth {child} skipped: {exc}")
        return None


def on_stillbirth(conn, mother, father, seed, day_ord):
    """Rolled at term in _deliver: NO child node exists. Private (the
    mother's kin and household, the father only if bound to her)."""
    try:
        legit = parents_bound(conn, mother, father)
        place, fort, circle = _birth_circle(conn, mother, father, "", legit)
        roles = {father: "father"} if legit else {}
        return mint(
            conn, "stillbirth", mother, minute=_minute_of(day_ord, 4),
            deed_id=f"deed_stillbirth_{_h(f'{mother}|{seed}')}", roles=roles,
            parties=[mother] + ([father] if legit else []),
            place_id=place, fort_id=fort, knowers=circle,
            allow_player=(father,) if legit else ())
    except Exception as exc:
        print(f"[life_deeds] on_stillbirth {mother} skipped: {exc}")
        return None


def on_miscarriage(conn, mother, father, day_ord, due_ord, months=0):
    """Rolled in the early daily pregnancy pass. Private to the bone: the
    mother and a bound father know; her close kin once she KNOWS (3 months);
    the household and the county do not."""
    try:
        legit = parents_bound(conn, mother, father)
        place = location_of(conn, mother)
        fort = home_fort(conn, place)
        circle = []
        if int(months) >= 3:
            circle = [c for c in kin_circle(conn, mother) if c != father]
        roles = {father: "father"} if legit else {}
        return mint(
            conn, "miscarriage", mother, minute=_minute_of(day_ord, 5),
            deed_id=f"deed_miscarriage_{_h(f'{mother}|{due_ord}')}",
            roles=roles, parties=[mother] + ([father] if legit else []),
            place_id=place, fort_id=fort,
            knowers=circle + (spouses_of(conn, mother) if legit else []),
            allow_player=(father,) if legit else ())
    except Exception as exc:
        print(f"[life_deeds] on_miscarriage {mother} skipped: {exc}")
        return None


# --------------------------------------------------------------------------
# R8: betrothal, wedding, and the rites that follow
# --------------------------------------------------------------------------

def _groom_bride(conn, a, b):
    ga = _one(conn, "MATCH (c:Character {id: $id}) RETURN c.gender", {"id": a})
    if ga and ga[0] == "Male":
        return a, b
    gb = _one(conn, "MATCH (c:Character {id: $id}) RETURN c.gender", {"id": b})
    if gb and gb[0] == "Male":
        return b, a
    return a, b


def wedding_id(a, b):
    return f"deed_wedding_{_h(_pair_key(a, b))}"


def _couple_circle(conn, groom, bride):
    out = []
    for c in (groom, bride):
        out += kin_circle(conn, c)
    # One household read per DISTINCT fort: a couple living under one roof
    # (the usual case) asked fort_roster twice for the same answer, and a
    # weekly pairing pass betroths dozens of couples in a single day.
    forts = []
    for c in (groom, bride):
        f = home_fort(conn, location_of(conn, c))
        if f not in forts:
            forts.append(f)
    for f in forts:
        out += household(conn, f)
    return [c for c in out if c not in (groom, bride)]


def betrothal(conn, a, b, wed_day, today=None, arrangers=(), present=None,
              stances=None, withhold=None):
    """religion_mechanics.betroth (live callers only): the promise is a deed.
    `wed_day` is the day the wedding is set for, `today` the day it is made.
    `arrangers` (deed reactions P1): the rulers who SEALED the match (the
    match instrument: proposer and answerer) - INVOLVED_IN role 'arranger',
    what the couple's circle echoes their stance toward. None for a parish
    self-match (matchmaking): there the couple have only each other.
    THE PRESENCE GATE (deed reactions P3, a sealed contract): with `present`
    given, only the groom / bride in it learn the deed at once - one who was
    told of the match, or stands under an arranger's roof; an absent one
    hears it later (the word, a letter, a herald). The arrangers always know
    (they sealed it). `stances` {cid: (stance, why)}: the views the couple
    and their kin took of the contract, kept as their view of the deed.
    `withhold`: souls of the contract NOT yet told of it (a guardian is the
    couple's kin) - kept out of the first knowers; they are told, or hear it
    by the word, later (contracts._watch_word: the last to know)."""
    try:
        groom, bride = _groom_bride(conn, a, b)
        minute = _minute_of(today, 9) if today else deeds._now(conn)
        arr = [c for c in dict.fromkeys(arrangers or ()) if c]
        roles = {bride: "bride"}
        also = []
        for c in arr:
            if c in roles:
                also.append((c, "arranger"))    # she arranged her own match
            else:
                roles[c] = "arranger"           # the groom himself: + actor
        couple = [groom, bride]
        if present is not None:
            couple = [c for c in couple if c in present or c in arr]
        held = set(withhold or ()) - set(arr)
        circle = [c for c in _couple_circle(conn, groom, bride) if c not in held]
        return mint(
            conn, "betrothal", groom, minute=minute,
            deed_id=f"deed_betrothal_{_h(_pair_key(groom, bride) + '|' + str(minute // 1440))}",
            roles=roles, parties=couple + arr, also=also,
            place_id=location_of(conn, groom),
            knowers=circle,
            facts=[f"wed_day:{wed_day}"],
            allow_player=(groom, bride, *arr), preset=stances)
    except Exception as exc:
        print(f"[life_deeds] betrothal skipped: {exc}")
        return None


def wedding(conn, a, b, day):
    """religion_mechanics.wed (live callers only): ONE wedding deed per pair,
    at the rite hour. The wedding_rite beat, resolving later, only adds the
    congregation and the end minute (on_ceremony) - never a second deed.
    The pair's own affair, if any, became the marriage: closed, no deed."""
    try:
        groom, bride = _groom_bride(conn, a, b)
        minute = _minute_of(day, 11)
        did = mint(
            conn, "wedding", groom, minute=minute, deed_id=wedding_id(a, b),
            roles={bride: "bride"}, parties=[groom, bride],
            place_id=location_of(conn, groom),
            knowers=_couple_circle(conn, groom, bride),
            allow_player=(groom, bride))
        close_affair(conn, a, b, minute, mint=False)
        # A bride or groom who holds a live lover who is NOT the spouse decides
        # whether to carry on (deed reactions P2: the model for an enriched
        # soul, a rules roll off their stance on this wedding for a thin one).
        try:
            from db import reaction_lane
            reaction_lane.on_wedding(conn, a, b, did or "", minute)
        except Exception as exc:
            print(f"[life_deeds] wedding tryst skipped: {exc}")
        return did
    except Exception as exc:
        print(f"[life_deeds] wedding skipped: {exc}")
        return None


def _event_fort(conn, ev):
    row = _one(conn, "MATCH (e:EventNode {id: $id}) RETURN e.fort_id",
               {"id": ev["id"]})
    return (row[0] if row and row[0] else "") or ""


def _end_of(ev):
    return int(ev.get("abs_minute") or 0) + int(ev.get("duration_min") or 0)


def on_ceremony(conn, ev):
    """drama_engine._resolve_ceremony (flag-guarded, once per rite). Weddings
    add knowers; only feast_revel / blot_ceremony mint a feast (never
    feast_rite / holy_service); a baptism mints a naming."""
    try:
        key = ev.get("template_key")
        if key == "wedding_rite":
            return _rite_wedding(conn, ev)
        if key in ("feast_revel", "blot_ceremony"):
            return _rite_feast(conn, ev)
        if key == "baptism_rite":
            return _rite_naming(conn, ev)
    except Exception as exc:
        print(f"[life_deeds] ceremony {ev.get('id')} skipped: {exc}")
    return None


def _congregation(conn, ev):
    det = ev.get("detail_obj") or {}
    cong = [c for c in det.get("congregation", []) if c]
    allow = ()
    if (det.get("flags") or {}).get("player_attended"):
        pid = _player(conn)
        if pid:
            cong.append(pid)
            allow = (pid,)
    return cong, allow


def _fill_place(conn, did, ev):
    """The marriage was recorded before the rite had a room: fill a blank
    place (never overwrite a known one - record's own rule)."""
    fort = _event_fort(conn, ev)
    room = ev.get("room_id") or ""
    have = _one(conn, "MATCH (d:Deed {id: $d}) RETURN d.place_id, d.fort_id",
                {"d": did})
    if not have:
        return
    if (not have[0] and room) or (not have[1] and fort):
        conn.execute("MATCH (d:Deed {id: $d}) SET d.place_id = $p, "
                     "d.fort_id = $f",
                     {"d": did, "p": have[0] or room, "f": have[1] or fort})


def _set_count(conn, did, n):
    row = _one(conn, "MATCH (d:Deed {id: $d}) RETURN d.facts", {"d": did})
    facts = [f for f in ((row[0] if row else "") or "").split(",")
             if f and not f.startswith("n:")]
    facts.append(f"n:{int(n)}")
    conn.execute("MATCH (d:Deed {id: $d}) SET d.facts = $f",
                 {"d": did, "f": ",".join(facts)})


def _rite_wedding(conn, ev):
    a, b = ev.get("subject_id") or "", ev.get("target_id") or ""
    did = wedding_id(a, b)
    if not deeds.get(conn, did):
        return None          # no marriage deed to attend: NEVER mint a second
    cong, allow = _congregation(conn, ev)
    cong = [c for c in cong if c not in (a, b)]     # the couple are no guests
    minute = int(ev.get("abs_minute") or 0)
    know(conn, did, cong, minute, SIGHTED_VIA, "wedding", allow=allow)
    for c in cong:
        if c != _player(conn):
            deeds._involve(conn, c, did, "guest")
    _set_end(conn, did, _end_of(ev))
    _set_count(conn, did, len(cong))
    _fill_place(conn, did, ev)
    return did


def _rite_feast(conn, ev):
    det = ev.get("detail_obj") or {}
    fort = _event_fort(conn, ev)
    host = ""
    try:
        from db import drama_engine as de
        lord = de._fort_lord(conn, fort) if fort else None
        host = lord["cid"] if lord else ""
    except Exception:
        host = ""
    host = host or ev.get("subject_id") or ""
    if not host:
        return None
    cong, allow = _congregation(conn, ev)
    guests = [c for c in cong if c != host]
    minute = int(ev.get("abs_minute") or 0)
    did = mint(
        conn, "feast", host, minute=minute,
        deed_id=f"deed_feast_{_h(ev['id'])}",
        roles={c: "guest" for c in guests}, parties=[host],
        knowers=guests + household(conn, fort),
        place_id=ev.get("room_id") or "", fort_id=fort, via=SIGHTED_VIA,
        facts=[f"what:{det.get('feast_name') or 'a feast'}",
               f"n:{len(guests)}"],
        end_minute=_end_of(ev), allow_player=allow)
    return did


def record_baptism_godparent(conn, child, godparent_id, parents=None,
                             place_id="", minute=0, knowers=()):
    """Mint idempotent `deed_godparent_<child>` + HAS_MET + warm opinion floor."""
    if not child or not godparent_id or child == godparent_id:
        return None
    try:
        from db import deeds
        if parents is None:
            parents = [r[0] for r in _rows(
                conn, "MATCH (p:Character)-[:IS_PARENT_OF]->(k:Character {id: $k}) RETURN p.id ORDER BY p.id",
                {"k": child})]
        parents = [p for p in parents if p and p != godparent_id]
        did = deeds.record(
            conn, "godparent", godparent_id, subject_ids=[child],
            also=[(p, "parent") for p in parents], place_id=place_id or "",
            minute=int(minute or 0), facts=["rite:baptism"], origin="play",
            deed_id=f"deed_godparent_{child}", witnesses=())
        for kcid in dict.fromkeys(([godparent_id] + parents + list(knowers or ())) if did else ()):
            if kcid and kcid != child:
                try:
                    deeds.learn(conn, kcid, did, "saw", int(minute or 0), queue=False)
                except Exception:
                    pass
        if not _one(conn, "MATCH (a:Character {id: $a})-[:HAS_MET]-(b:Character {id: $b}) RETURN a.id ORDER BY a.id LIMIT 1",
                    {"a": godparent_id, "b": child}):
            conn.execute("MATCH (a:Character {id: $a}), (b:Character {id: $b}) CREATE (a)-[:HAS_MET]->(b)",
                         {"a": godparent_id, "b": child})
        for p in parents:
            for a, b in ((godparent_id, p), (p, godparent_id)):
                orow = _one(conn, "MATCH (x:Character {id: $a})-[r:OPINION_OF]->(y:Character {id: $b}) "
                                  "RETURN r.score ORDER BY x.id LIMIT 1", {"a": a, "b": b})
                if orow is None:
                    conn.execute("MATCH (x:Character {id: $a}), (y:Character {id: $b}) CREATE (x)-[:OPINION_OF {score: 15}]->(y)",
                                 {"a": a, "b": b})
                elif int(orow[0] or 0) < 15:
                    conn.execute("MATCH (x:Character {id: $a})-[r:OPINION_OF]->(y:Character {id: $b}) SET r.score = 15",
                                 {"a": a, "b": b})
        return did
    except Exception as exc:
        print(f"[life_deeds] godparent deed skipped ({child}): {exc}")
        return None


def _rite_naming(conn, ev):
    det = ev.get("detail_obj") or {}
    child = det.get("child") or ""
    if not child:
        return None
    cong, allow = _congregation(conn, ev)
    parents = [p for p in (ev.get("subject_id"), ev.get("target_id")) if p]
    bound = len(parents) == 2 and parents_bound(conn, parents[0], parents[1])
    if len(parents) == 2 and not bound:
        # a bastard's father is no party on a public deed (same rule as
        # on_birth): keep the parent(s) who are not men.
        keep = []
        for p in parents:
            g = _one(conn, "MATCH (c:Character {id: $id}) RETURN c.gender",
                     {"id": p})
            if not (g and g[0] == "Male"):
                keep.append(p)
        parents = keep
    fort = _event_fort(conn, ev)
    roles = {p: "parent" for p in parents}
    off = det.get("officiant") or ""
    if off and off not in roles:
        roles[off] = "officiant"
    gp = det.get("godparent") or ""
    if gp:
        record_baptism_godparent(
            conn, child, gp, parents=parents, place_id=ev.get("room_id") or "",
            minute=int(ev.get("abs_minute") or 0), knowers=cong)
    return mint(
        conn, "naming", child, minute=int(ev.get("abs_minute") or 0),
        deed_id=f"deed_naming_{child}",
        roles=roles, parties=[],
        knowers=parents + ([off] if off else []) + cong,
        place_id=ev.get("room_id") or "",
        fort_id=fort, via=SIGHTED_VIA, end_minute=_end_of(ev),
        facts=[f"what:{det.get('rite_style') or 'named'}"],
        allow_player=tuple(allow) + (tuple(parents) if bound else ()))


def on_funeral(conn, ev):
    """drama_engine._resolve_funeral: the funeral_beat resolves -> a funeral
    deed (rite from the beat's detail, mourners from its detail)."""
    try:
        dead = ev.get("subject_id") or ""
        if not dead:
            return None
        det = ev.get("detail_obj") or {}
        mourners = [c for c in det.get("mourners", []) if c and c != dead]
        chief = ev.get("target_id") or ""
        fort = _event_fort(conn, ev)
        roles = {c: "mourner" for c in mourners if c != chief}
        if chief:
            roles[chief] = "chief_mourner"
        allow = ()
        pid = _player(conn)
        if pid and fort and home_fort(conn, location_of(conn, pid)) == fort:
            allow = (pid,)            # he stood under the roof that morning
        return mint(
            conn, "funeral", dead, minute=int(ev.get("abs_minute") or 0),
            deed_id=f"deed_funeral_{dead}", roles=roles,
            knowers=mourners + ([chief] if chief else []) + list(allow),
            place_id=ev.get("room_id") or "", fort_id=fort, via=SIGHTED_VIA,
            end_minute=_end_of(ev), facts=[f"what:{det.get('rite') or 'burial'}"],
            allow_player=allow)
    except Exception as exc:
        print(f"[life_deeds] funeral skipped: {exc}")
        return None


# --------------------------------------------------------------------------
# R5: a title changes hands (descriptor from titles.transfer), alliances
# --------------------------------------------------------------------------

def title_transfer(conn, desc):
    """Mint `title_transfer` from titles.transfer's descriptor, POST-COMMIT at
    every caller. Receiver = actor, the loser rides as 'loser'."""
    try:
        if not desc or desc.get("kind") != "title_transfer":
            return None
        to_cid, from_cid = desc.get("to_cid") or "", desc.get("from_cid") or ""
        tid = desc.get("tid") or ""
        if not to_cid or not tid or to_cid == from_cid:
            return None
        day = int(desc.get("day_ord") or 0)
        minute = _minute_of(day, 10) if day else deeds._now(conn)
        cap = _one(conn, "MATCH (t:TitleNode {id: $t})-[:CAPITAL_LOCATION]->"
                         "(l:LocationNode) RETURN l.id ORDER BY l.id LIMIT 1",
                   {"t": tid})
        place = cap[0] if cap else ""
        fort = home_fort(conn, place)
        circle = kin_circle(conn, to_cid) + (kin_circle(conn, from_cid)
                                             if from_cid else [])
        roles = {from_cid: "loser"} if from_cid else {}
        return mint(
            conn, "title_transfer", to_cid, minute=minute,
            deed_id=f"deed_title_{_h(f'{tid}|{to_cid}|{day}')}",
            roles=roles, parties=[to_cid], place_id=place, fort_id=fort,
            knowers=([from_cid] if from_cid else []) + circle
            + household(conn, fort),
            facts=[f"what:{_title_name(conn, tid)}",
                   f"how:{desc.get('cause') or ''}"],
            allow_player=(to_cid, from_cid))
    except Exception as exc:
        print(f"[life_deeds] title_transfer skipped: {exc}")
        return None


def _ruler(conn, tid):
    try:
        from db import alliances
        return alliances.ruler_of(conn, tid) or ""
    except Exception:
        return ""


def alliance_formed(conn, ta, tb, day):
    """alliances.consent, when the pact is newly sealed in play."""
    try:
        ra, rb = _ruler(conn, ta), _ruler(conn, tb)
        if not ra or not rb or ra == rb:
            return None
        key = _pair_key(ta, tb)
        return mint(
            conn, "alliance_formed", ra, minute=_minute_of(day, 12),
            deed_id=f"deed_alliance_{_h(f'{key}|{int(day)}')}",
            roles={rb: "ruler"}, parties=[ra, rb], ongoing=True,
            knowers=kin_circle(conn, ra) + kin_circle(conn, rb),
            facts=[f"what:{_title_name(conn, ta)} and {_title_name(conn, tb)}"],
            allow_player=(ra, rb))
    except Exception as exc:
        print(f"[life_deeds] alliance_formed skipped: {exc}")
        return None


def alliance_broken(conn, ta, tb, day, why="", breaker=None):
    """alliances._record_broken (all four callers). `breaker` is the title
    that broke it; None (the bond between the houses simply ended) leaves both
    rulers as plain 'ruler's, so no grief rule lands on a man who broke
    nothing. The alliance_formed deed between them, if any, is closed."""
    try:
        ra, rb = _ruler(conn, ta), _ruler(conn, tb)
        if not ra or not rb or ra == rb:
            return None
        minute = _minute_of(day, 12)
        if breaker and breaker == tb:
            ra, rb = rb, ra
        broke = bool(breaker)
        key = _pair_key(ta, tb)
        did = mint(
            conn, "alliance_broken", ra, minute=minute,
            deed_id=f"deed_alliance_broken_{_h(f'{key}|{int(day)}|{why}')}",
            roles={rb: "broken" if broke else "ruler"}, parties=[ra],
            knowers=[rb] + kin_circle(conn, ra) + kin_circle(conn, rb),
            facts=[f"what:{why}"], allow_player=(ra, rb),
            # a real breaker is judged (virtues: betrays Loyal); a bond that
            # simply ended is a fact, no one's betrayal (OPEN_ITEMS L2563)
            feel="esteem" if broke else False)
        _close_between(conn, "alliance_formed", ra, rb, minute)
        return did
    except Exception as exc:
        print(f"[life_deeds] alliance_broken skipped: {exc}")
        return None


# --------------------------------------------------------------------------
# R9: the Span's gatherings - one deed per pursuit per Span
# --------------------------------------------------------------------------

def span_gathering(conn, span, kind, lord, fort_id, companions, now_min,
                   pursuit=""):
    """At most ONE feast / hunt deed per pursuit per Span. The flag lives in
    the span state (`span['life_deeds']`), so a second, third, fourth beat of
    the same pursuit mints nothing."""
    try:
        flag = span.setdefault("life_deeds", {})
        if flag.get(pursuit or kind):
            return None
        spec = _spec(kind)
        span_id = str(span.get("id") or "sp_0")
        table = deed_catalog.particulars(spec, "noble") if spec else ()
        what = ""
        if table:
            what = table[int(zlib.crc32(
                f"{span_id}|{kind}|{pursuit}".encode()) % len(table))]
        comps = [c for c in (companions or ()) if c and c != lord]
        did = mint(
            conn, kind, lord, minute=int(now_min),
            deed_id=f"deed_{kind}_{_h(f'{span_id}|{pursuit or kind}')}",
            roles={c: ("guest" if kind == "feast" else "companion")
                   for c in comps},
            parties=[lord], knowers=comps, fort_id=fort_id or "",
            place_id=fort_id or "", via=SIGHTED_VIA,
            facts=[f"what:{what}" if what else "", f"n:{len(comps)}"],
            allow_player=(lord,))
        if did:
            flag[pursuit or kind] = did
        return did
    except Exception as exc:
        print(f"[life_deeds] span {kind} skipped: {exc}")
        return None


# --------------------------------------------------------------------------
# R10: the one affair-closer
# --------------------------------------------------------------------------

_OPEN_PARENT = (
    "MATCH (x:Character {id: $a})-[r1:INVOLVED_IN]->(d:Deed)"
    "<-[r2:INVOLVED_IN]-(y:Character {id: $b}) "
    "WHERE d.kind = 'intimacy' AND d.ongoing = true "
    "AND coalesce(d.part_of, '') = '' "
    "AND r1.role IN ['actor', 'partner'] AND r2.role IN ['actor', 'partner'] "
    "RETURN DISTINCT d.id ORDER BY d.id")


def _close(conn, ids, minute):
    for did in ids:
        conn.execute("MATCH (d:Deed {id: $d}) SET d.ongoing = false, "
                     "d.end_minute = $m", {"d": did, "m": int(minute)})


def close_affair(conn, a, b, minute, mint=True):
    """Close every OPEN parent intimacy deed between a and b (kind 'intimacy',
    ongoing, no part_of - world-gen's secrets are such parents; the live
    occurrences carry part_of and are not parents): ongoing=false,
    end_minute=minute. With mint, one `affair_ended` (secret, the pair only)
    when something was closed. Returns the closed ids. Never raises."""
    try:
        if not a or not b or a == b:
            return []
        ids = [r[0] for r in _rows(conn, _OPEN_PARENT, {"a": a, "b": b})]
        if not ids:
            return []
        _close(conn, ids, minute)
        if mint:
            mint_affair_ended(conn, a, b, minute, ids[0])
        return ids
    except Exception as exc:
        print(f"[life_deeds] close_affair skipped: {exc}")
        return []


def mint_affair_ended(conn, a, b, minute, parent_id="", teach_player=True):
    """`affair_ended`: secret, the pair only (record gives both 'did').
    teach_player=False (deed reactions P2 review): the PLAYER, if he is one of
    the pair, is NOT taught - he does not "just know" (word.py's law); the
    other lover knows it first-hand and tells him by word (reaction_lane.end_it
    sends it through word.send_word)."""
    kind, minute, ref = "affair_ended", int(minute), parent_id
    try:
        pid = "" if teach_player else (_player(conn) or "")
        hide = bool(pid) and pid in (a, b)
        did = deeds.record(
            conn, kind, a, partner_ids=[b], minute=minute, origin="play",
            crime_key="", ref_id=ref or "",
            deed_id=f"deed_{kind}_{_h(_pair_key(a, b) + '|' + str(minute))}",
            place_id=location_of(conn, a), teach_doers=not hide)
        if did and hide:
            for c in (a, b):
                if c != pid:
                    deeds.learn(conn, c, did, "did", minute, feel=False,
                                queue=False)
        return did
    except Exception as exc:
        print(f"[life_deeds] {kind} skipped: {exc}")
        return None


def close_affairs_of(conn, cid, minute, mint=False):
    """Every open parent affair `cid` is in (death: nothing to mint)."""
    out = []
    try:
        rows = _rows(
            conn,
            "MATCH (x:Character {id: $a})-[r1:INVOLVED_IN]->(d:Deed)"
            "<-[r2:INVOLVED_IN]-(y:Character) "
            "WHERE d.kind = 'intimacy' AND d.ongoing = true "
            "AND coalesce(d.part_of, '') = '' AND y.id <> $a "
            "AND r1.role IN ['actor', 'partner'] "
            "AND r2.role IN ['actor', 'partner'] "
            "RETURN DISTINCT d.id, y.id ORDER BY d.id, y.id", {"a": cid})
        _close(conn, sorted({r[0] for r in rows}), minute)
        out = [r[0] for r in rows]
        if mint:
            for other in sorted({r[1] for r in rows}):
                mint_affair_ended(conn, cid, other, minute,
                                  next(r[0] for r in rows if r[1] == other))
    except Exception as exc:
        print(f"[life_deeds] close_affairs_of {cid} skipped: {exc}")
    return out


def _close_between(conn, kind, a, b, minute):
    """Close any ongoing `kind` deed that both a and b are in."""
    try:
        ids = [r[0] for r in _rows(
            conn,
            "MATCH (x:Character {id: $a})-[:INVOLVED_IN]->(d:Deed)"
            "<-[:INVOLVED_IN]-(y:Character {id: $b}) "
            "WHERE d.kind = $k AND d.ongoing = true "
            "RETURN DISTINCT d.id ORDER BY d.id",
            {"a": a, "b": b, "k": kind})]
        _close(conn, ids, minute)
        return ids
    except Exception as exc:
        print(f"[life_deeds] close {kind} skipped: {exc}")
        return []


# --------------------------------------------------------------------------
# Deed-reactions batch: naming for every birth, office granted, oath of
# fealty, illness survived, nursed. Each keyed (idempotent), None on failure.
# --------------------------------------------------------------------------

def on_naming_plain(conn, child, day_ord, fort_id="", officiant="",
                    parents=None):
    """A babe with no baptism beat (a commoner's, or a noble's when no
    chaplain could be found) is named a week after the birth. Same deed id as
    _rite_naming (`deed_naming_<child>`), so a later rite converges on one
    deed. The officiant, if the caller found one, rides as a role."""
    try:
        if parents is None:
            parents = [r[0] for r in _rows(
                conn, "MATCH (p:Character)-[:IS_PARENT_OF]->"
                      "(k:Character {id: $k}) RETURN p.id ORDER BY p.id",
                {"k": child})]
        parents = [p for p in parents if p]
        bound = len(parents) == 2 and parents_bound(conn, parents[0], parents[1])
        if len(parents) == 2 and not bound:
            # a bastard's father is no party on a public deed (as on_birth).
            keep = []
            for p in parents:
                g = _one(conn, "MATCH (c:Character {id: $id}) RETURN c.gender",
                         {"id": p})
                if not (g and g[0] == "Male"):
                    keep.append(p)
            parents = keep
        place = location_of(conn, child)
        if not fort_id:
            fort_id = home_fort(conn, place)
        roles = {p: "parent" for p in parents}
        if officiant and officiant not in roles:
            roles[officiant] = "officiant"
        circle = [c for c in household(conn, fort_id) if c != child]
        return mint(
            conn, "naming", child, minute=_minute_of(day_ord, 10),
            deed_id=f"deed_naming_{child}", roles=roles, parties=parents,
            knowers=parents + ([officiant] if officiant else []) + circle,
            place_id=place, fort_id=fort_id, via=SIGHTED_VIA,
            facts=["what:named"],
            # the parents who remain keep their own child's naming: an unwed
            # or widowed mother (the player too) stays; only a bastard's
            # father was dropped above.
            allow_player=tuple(parents))
    except Exception as exc:
        print(f"[life_deeds] on_naming_plain {child} skipped: {exc}")
        return None


def _own_fort(conn, cid):
    """The fort a lord's own court sits in: the seat of his highest title,
    else wherever he stands. '' when neither is found. (A captive stands in
    his captor's dungeon, so the title is read first.)"""
    try:
        from db import titles
        held = titles._held(conn, cid)
        if held:
            f = titles.county_fort(conn, held[0][0])
            if f and home_fort(conn, f):
                return home_fort(conn, f)
    except Exception:
        pass
    return home_fort(conn, location_of(conn, cid))


def office_granted(conn, lord, officer, seat, day_ord, minute=None,
                   swap=False):
    """council_engine.appoint: `officer` is seated as the lord's `seat`.
    Public; the officer's kin and the lord's household learn.

    THE ACTOR IS THE OFFICER (the catalogue's first role; line '{lord} made
    {officer} {what}'), the lord rides as 'lord'. The officer is a KNOWER, not
    a party, so the 'glad' regard rule warms him to the lord - except on a
    `swap` of two sitting councillors, which is neither gift nor insult
    (council_hire_probe B.4): feelings off. `minute`: the seam's own moment
    when it knows one, else the appointment's day at eleven."""
    try:
        if not lord or not officer or not seat:
            return None
        seat = str(seat).strip().lower()
        day_ord = int(day_ord)
        if minute is None:
            minute = _minute_of(day_ord, 11)
        place = location_of(conn, lord)
        fort = home_fort(conn, place)
        want = f"deed_office_{_h(f'{officer}|{seat}|{day_ord}')}"
        # mint records with teach_doers=False (deed reactions P1): the officer,
        # though the actor, is not a party here, so he learns as a KNOWER below
        # and his ('glad','officer') regard fires through learn - once. A swap
        # passes feel=False: no heart moves.
        return mint(
            conn, "office_granted", officer, minute=int(minute),
            deed_id=want,
            roles={lord: "lord"}, parties=[lord],
            place_id=place, fort_id=fort,
            knowers=[officer] + kin_circle(conn, officer)
            + household(conn, fort),
            facts=[f"what:{seat}"], allow_player=(lord, officer),
            feel=False if swap else None)
    except Exception as exc:
        print(f"[life_deeds] office_granted skipped: {exc}")
        return None


def oath_of_fealty(conn, vassal, lord, minute, place_id=""):
    """A de facto vassalage written in play: `vassal` swore fealty to `lord`.
    Keyed per (vassal, lord, day) so a re-run cannot double it. The vassal's
    own court (his seat's household) learns he swore, as the lord's does."""
    try:
        if not vassal or not lord or vassal == lord:
            return None
        minute = int(minute)
        place = place_id or location_of(conn, lord)
        fort = home_fort(conn, place)
        own = _own_fort(conn, vassal)
        circle = household(conn, fort)
        if own and own != fort:
            circle = circle + household(conn, own)
        return mint(
            conn, "oath_of_fealty", vassal, minute=minute,
            deed_id=f"deed_fealty_{_h(f'{vassal}|{lord}|{minute // 1440}')}",
            roles={lord: "lord"}, parties=[vassal, lord],
            place_id=place, fort_id=fort,
            knowers=kin_circle(conn, vassal) + kin_circle(conn, lord)
            + circle,
            allow_player=(vassal, lord))
    except Exception as exc:
        print(f"[life_deeds] oath_of_fealty skipped: {exc}")
        return None


_ILLNESS_NAMES = ("the sweating fever", "the spotted pox",
                  "a winter lung-fever", "the bloody flux")


def _ailment_for(cid, day, ailment=""):
    """A concrete ailment: the caller's if it names one, else a deterministic
    pick from the catalogue's illness names (never 'a sickness'). Keyed on the
    sufferer and the day so the sickbed and the physician agree."""
    ailment = (ailment or "").strip()
    if ailment and ailment != "a sickness":
        return ailment
    return _ILLNESS_NAMES[zlib.crc32(f"illname|{cid}|{day}".encode())
                          % len(_ILLNESS_NAMES)]


def illness_survived(conn, cid, minute, ailment=""):
    """A soul came through a sickness. Private: only he knows. ONE per
    (soul, day) - no ailment in the id - so the sickbed and a physician's
    cure (or Ill and Feverish cured together) cannot mint two. Never for a
    wound."""
    try:
        minute = int(minute)
        day = minute // 1440
        ailment = _ailment_for(cid, day, ailment)
        return mint(
            conn, "illness_survived", cid, minute=minute,
            deed_id=f"deed_illness_{_h(f'{cid}|{day}')}",
            parties=[cid], place_id=location_of(conn, cid),
            facts=[f"what:{ailment}"], allow_player=(cid,))
    except Exception as exc:
        print(f"[life_deeds] illness_survived skipped: {exc}")
        return None


def nursed(conn, carer, patient, minute, ailment=""):
    """A physician's treatment of an Ill / Feverish patient took. Private to
    the pair. ONE per (carer, patient, day)."""
    try:
        if not carer or not patient or carer == patient:
            return None
        minute = int(minute)
        day = minute // 1440
        ailment = _ailment_for(patient, day, ailment)
        return mint(
            conn, "nursed", carer, minute=minute,
            deed_id=f"deed_nursed_{_h(f'{carer}|{patient}|{day}')}",
            roles={patient: "other"}, parties=[carer, patient],
            place_id=location_of(conn, patient),
            facts=[f"what:{ailment}"],
            allow_player=(carer, patient))
    except Exception as exc:
        print(f"[life_deeds] nursed skipped: {exc}")
        return None


# --------------------------------------------------------------------------
# Deed reactions P3: the contracts' deeds (db/contracts.py) - a match broken
# by a ruler who relented, an appeal and its answer, a night that went no
# further. Each keyed (idempotent), None on failure.
# --------------------------------------------------------------------------

def _fort_household(conn, cid):
    return household(conn, home_fort(conn, location_of(conn, cid)))


def betrothal_broken(conn, jilter, jilted, day, freed="", stances=None):
    """religion_mechanics.break_betrothal: a RULER broke a sealed match on an
    appeal (only a partner's ruler may). jilter = that ruler, jilted = the
    one whose promise is broken off, freed = the soul it was broken FOR (his
    own child, who begged it). Who learns at once: the jilter (he did it), the
    freed (he told her - glad of it, unless the contract says otherwise), his
    kin and his household. The jilted and their house learn it by the letter
    the contracts send, or by the word - never here."""
    try:
        if not jilter or not jilted or jilter == jilted:
            return None
        minute = _minute_of(day, 12)
        roles = {jilted: "jilted"}
        if freed and freed not in (jilter, jilted):
            roles[freed] = "freed"
        pre = {}
        if freed:
            pre[freed] = ("glad", "freed")
        pre.update(stances or {})
        return mint(
            conn, "betrothal_broken", jilter, minute=minute,
            deed_id=f"deed_betrothal_broken_{_h(_pair_key(jilter, jilted) + '|' + str(minute // 1440))}",
            roles=roles, parties=[jilter],
            knowers=([freed] if freed else []) + kin_circle(conn, jilter)
            + _fort_household(conn, jilter),
            place_id=location_of(conn, jilter),
            allow_player=(jilter, jilted, freed), preset=pre)
    except Exception as exc:
        print(f"[life_deeds] betrothal_broken skipped: {exc}")
        return None


APPEAL_WORDS = {"held_firm": "held to the match", "relented": "the match given up",
                "bargained": "terms agreed"}


def appeal(conn, appellant, ruler, answer, day, ref_id="", for_cid="", seq=0):
    """An appeal against a match, ANSWERED (contracts: the ruler held firm,
    relented or bargained - the fact `answer:<it>`). Private: the two of them
    learn it first-hand, the appellant's close kin are told. ONE per
    (appellant, contract, answer `seq`): a bargain that leaves the appeal
    open and the ruler's next word are two deeds, not one."""
    try:
        if not appellant or not ruler or appellant == ruler:
            return None
        minute = _minute_of(day, 15)
        what = APPEAL_WORDS.get(answer, "")
        return mint(
            conn, "appeal", appellant, minute=minute,
            deed_id=f"deed_appeal_{_h(f'{appellant}|{ref_id or day}|{int(seq or 0)}')}",
            roles={ruler: "ruler"}, parties=[appellant, ruler],
            knowers=kin_circle(conn, appellant), ref_id=ref_id or "",
            place_id=location_of(conn, appellant),
            facts=[f"answer:{answer}", f"what:{what}" if what else "",
                   f"for:{for_cid}" if for_cid else ""],
            allow_player=(appellant, ruler))
    except Exception as exc:
        print(f"[life_deeds] appeal skipped: {exc}")
        return None


# bf1031: the day a bond BEGAN, as a deed - lovers (secret, the pair only),
# friends and rivals (private). The Deeds window showed "became rivals" from
# world-gen but nothing for a lover or a friend made in play.
BOND_BEGUN_KINDS = ("lovers_begun", "friendship_begun", "rivalry_begun")


def bond_begun(conn, kind, a, b, minute=None):
    """Mint `kind` (one of BOND_BEGUN_KINDS) for the pair ONCE: nothing when a
    deed of that kind already joins them (world-gen's, a doctor's, an earlier
    live one), so a second call, a rerun or a bond made and unmade and made
    again never doubles it. The parties learn it first-hand; NO ONE else is
    told (lovers_begun is a secret; the gossip lane never carries it).
    -> the deed id, or None. Never raises."""
    try:
        if kind not in BOND_BEGUN_KINDS or not conn or not a or not b or a == b:
            return None
        # The LORD'S bonds only. This door is reached by every friendship and
        # rivalry the realm settles each day (familiarity.settle_bonds, the
        # drama engine); a deed per NPC pair would grow the Deed table without
        # end for a window only the lord reads. NPC pairs keep their origins
        # from world-gen and their history in the recollection.
        _pid = deeds._player_id_of(conn, {})
        if not _pid or _pid not in (a, b):
            return None
        if _one(conn, "MATCH (x:Character {id: $a})-[:INVOLVED_IN]->(d:Deed)"
                      "<-[:INVOLVED_IN]-(y:Character {id: $b}) "
                      "WHERE d.kind = $k RETURN d.id LIMIT 1",
                {"a": a, "b": b, "k": kind}):
            return None
        if minute is None:
            minute = deeds._now(conn)
        what = ""
        if kind == "rivalry_begun":
            from db.edge_memory_engine import _rivalry_ground
            what = " ".join(str(_rivalry_ground(a, b)).replace(",", " ").split())
        x, y = sorted((a, b))
        return mint(
            conn, kind, x, minute=int(minute),
            deed_id=f"deed_{kind}_{_h(_pair_key(a, b))}",
            roles={y: "other"}, parties=[x, y],
            place_id=location_of(conn, x),
            facts=[f"what:{what}"] if what else [],
            allow_player=(a, b))
    except Exception as exc:
        print(f"[life_deeds] {kind} skipped: {exc}")
        return None


def one_night(conn, a, b, minute, parent_id=""):
    """A bed between two with no lover tie that went NO FURTHER (contracts:
    the one-night matter ended without both saying yes). Private, the pair
    only. ONE per pair and night (the parent affair, else the day)."""
    try:
        if not a or not b or a == b:
            return None
        minute = int(minute)
        key = _pair_key(a, b) + "|" + (parent_id or str(minute // 1440))
        return mint(
            conn, "one_night", a, minute=minute,
            deed_id=f"deed_one_night_{_h(key)}",
            roles={b: "other"}, parties=[a, b], ref_id=parent_id or "",
            place_id=location_of(conn, a), allow_player=(a, b))
    except Exception as exc:
        print(f"[life_deeds] one_night skipped: {exc}")
        return None
