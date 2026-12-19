"""rumours.py — THE WORD W6a: how rumours are born (garbled, invented, planted).

A rumour is a Deed row with `rumour = true` whose cast lives on `ALLEGED_IN`
(never `INVOLVED_IN`, so a false deed is never a memory, conviction, esteem
judgement, trait reveal, or doer row). Every reader routed through
`deeds.cast_of` / `deeds.cast_bulk` sees the alleged cast transparently, and
nothing in the player-facing text ever marks a rumour as false.

Three origins mint rumours through `mint`:
  * 'garbled'   — `maybe_garble`: when a teller passes a crime-side deed in
                  `word_spread.daily_pass`, with keyed odds `GARBLE_ODDS = 0.04`
                  (x2 when the teller has `Drunkard` — cited:
                  `prompt_ring/prompt_12.txt` "Visible Traits" loose tongue, as
                  `word_spread.TELLER_TRAIT` already cites), the actor is
                  swapped for another soul of the true actor's household whom
                  the teller knows (`HAS_MET` or `KNOWS_NAME`).
  * 'invented'  — `invent_daily`: a soul with `Deceitful` — cited:
                  `backend/db/soul.py:252` "You agree warmly, wear smiles as
                  armor, and mean none of it." (NOT `Vengeful`: `soul.py:251`
                  "You say nothing, hold grudges...") — whose `OPINION_OF` some
                  soul it knows is `<= -60`, with keyed daily odds `0.01`,
                  invents one private shameful deed about that soul, at most
                  once per 90 days, and holds it via `'did'`.
  * 'planted'   — `main._deed_chips` (`verb == "plant"`): the player plants a
                  rumour about a soul he can name (`KNOWS_NAME` or `HAS_MET`):
                  `plant` creates the claim (he alone holds it, `'did'`), then
                  the tell path tells everyone in earshot.

When an `'invented'` or `'planted'` rumour is later EXPOSED (W6b; C5g-1: a
look_into, or a liar cracking on the stand - never a bare acquittal),
`mint_slander` records a real `slander` deed (`actor = rumour_by`,
`victim = alleged actor`); a `'garbled'` slip is no slander.
"""
import zlib

from db import deed_catalog, deeds

GARBLE_ODDS = 0.04
INVENT_ODDS = 0.01
JEALOUS_INVENT_ODDS = 0.04      # burning romantic rival (jealousy_heat >= RIVAL_HEAT) daily tale odds
INVENT_OPINION_MAX = -60
INVENT_COOLDOWN_DAYS = 90

# CASES C5g-2b: the idle decision's two tale choices (PROMPT TEXT, Opus-written; idle_render shows
# them under FURTHER CHOICES only when the soul has a motive and the budget allows). {deed_words} is the
# tale in plain words ("took coin from the treasury"), {matter} the matter's words, {motive} the
# soul's own reason ("your grudge", "your envy of their office", "your hatred of them").
TALE_CHOICE_TEXT = (
    "- invent_tale: make up a tale that {target_name} {deed_words}, and keep it ready to tell "
    "(name {target_name} as target). It is a lie; if inquiry exposes it, the trail leads back "
    "to you as a formal slander crime. Answers {motive}.")

# CASES C7a: LAZY SUSPICION - a soul who knows a deed was done but not by whom may voice who he THINKS did it
# (a `suspected` tale, minted once when told). {deed_words} the deed in plain words, {suspect_name} his guess.
SUSPECT_CHOICE_TEXT = (
    "- gossip: tell {listener_name} who you think {deed_words} — {suspect_name}, by your own guess, for you did not "
    "see who did it (name {listener_name} as target). Said aloud it travels as a tale against {suspect_name}. "
    "Answers company.")

# the word the bringer carries to the lord (a household word fact; tokens resolve through the reader's namer)
WORD_BRING_FACT = "{bringer} would have the lord look into a matter against {accused}: {deed}."

BRING_CHOICE_TEXT = (
    "- bring_tale: take the matter of {matter} against {target_name} to the lord, to be looked into "
    "(name {target_name} as target). If it holds, they answer for it; if it falls, your word is "
    "doubted, and if inquiry exposes a fabricated tale, its maker answers for a formal slander crime. "
    "Answers {motive}.")

# CASES C5g-2b: {motive} words for the two choice texts above - DATA keyed by the motive the
# soul has toward the target (idle_engine._tale_motive's keys). These four phrases are shown to
# the model inside TALE_CHOICE_TEXT / BRING_CHOICE_TEXT, so they are prompt-adjacent: change them
# only with the choice texts (Opus).
MOTIVE_WORDS = {
    "grudge": "your grudge",
    "rival": "your rivalry",
    "envy": "your envy of their office",
    "hatred": "your hatred of them",
}
TALE_OPINION_MAX = -40          # a soul this cold toward another has a motive for a tale
TALE_BUDGET_DAYS = 30           # at most one invented tale per keep per this many days
OFFICE_ROLES = ("Steward", "Reeve", "Chancellor", "Treasurer", "Bailiff")
# kinds that need a body, a victim we cannot name, or a faith we cannot check: never a tale of them
_NO_TALE_KINDS = ("murder", "poison", "duel_slaying", "looted_dead", "lawful_kill", "heresy", "bite", "slander",
                  # court-only or no tale a hall would carry (render empty / need a court's proof):
                  "brawl", "broken_confidence", "usury", "perjury")
# a tale of a market wrong needs a soul who trades; every other kind needs only a living adult
TRADE_ROLES = ("Merchant", "Shipmaster", "Carter", "Miller", "Baker", "Brewer", "Tavern Keeper",
               "Fishmonger", "Salter", "Vintner", "Reeve")
TRADE_KINDS = ("false_measure", "forestalling", "smuggling")
ADULT_AGE = 16                  # nobody makes up a tale of a child, or a child's tale
# the bed tales are NOT catalog kinds: an `intimacy` deed with the facts deeds.law_of reads as
# adultery ('married_other') / fornication ('unwed'), a PARTNER alleged beside the target.
# against_nature tales are never made (the partner is of the other sex, so law_of never says it).
BED_TALES = {"adultery": ("intimacy", ("married_other",)), "fornication": ("intimacy", ("unwed",))}

_PLACE_TYPES = ("Fortification", "Settlement", "Village")


def _h01(key: str) -> float:
    """Deterministic 0..1 from a string key (word_spread._h01's recipe)."""
    return (zlib.crc32(key.encode()) % 100_000) / 100_000.0


def second_role_of(kind: str) -> str:
    """The second role a two-role catalogue kind takes when planted with a
    partner ('partner', 'victim', 'beneficiary', or the catalogue's roles[1])."""
    spec = deed_catalog.CATALOG.get(kind or "")
    if spec and len(spec.roles) > 1:
        return spec.roles[1]
    if kind in ("intimacy", "tenderness", "brawl"):
        return "partner"
    if kind == "gift":
        return "beneficiary"
    return "victim"


def _allege(conn, cid: str, deed_id: str, role: str, text: str = "") -> None:
    """Idempotently write one ALLEGED_IN edge (never INVOLVED_IN)."""
    if not cid or not deed_id:
        return
    role_s = str(role or "actor")
    if deeds._one(conn,
                  "MATCH (c:Character {id: $c})-[r:ALLEGED_IN]->"
                  "(d:Deed {id: $d}) WHERE r.role = $r RETURN r.role",
                  {"c": cid, "d": deed_id, "r": role_s}):
        return
    conn.execute(
        "MATCH (c:Character {id: $c}), (d:Deed {id: $d}) "
        "CREATE (c)-[:ALLEGED_IN {role: $r, text: $t}]->(d)",
        {"c": cid, "d": deed_id, "r": role_s, "t": str(text or "")})


def mint(conn, kind, alleged, *, origin, by, rumour_of="", minute=None,
         place_id="", fort_id="", facts=(), ref_id=""):
    """Mint one rumour Deed and its ALLEGED_IN edges; return its deed id.

    Writes `rumour = true`, `rumour_origin = origin`, `rumour_by = by`,
    `rumour_of = rumour_of`, and every Deed column explicitly (Kuzu Law 10:
    never insert a node with a STRING column NULL). Writes NO INVOLVED_IN and
    NO KNOWS_DEED (the caller teaches). Idempotent on a deterministic id
    derived from `(kind, alleged, origin, by, day)`.

    Origin `'coerced'` (CASES C6c-1: a false confession drawn out by torture) is a slip's kin, NOT a
    lie: it is in no ("invented", "planted") gate, so it mints no slander and brands no maker.
    """
    deeds.configure(conn)
    kind_s = str(kind or "").strip()
    cast = [(str(c), str(r or "actor")) for c, r in (alleged or ()) if c]
    if not kind_s or not cast:
        return ""
    if minute is None:
        minute = deeds._now(conn)
    minute = int(minute or 0)
    day = minute // 1440
    origin_s = str(origin or "")
    by_s = str(by or "")
    rof_s = str(rumour_of or "")
    cast_key = ",".join(f"{c}:{r}" for c, r in cast)
    did = (f"deed_{kind_s}_"
           f"{deeds.h(f'rumour|{kind_s}|{cast_key}|{origin_s}|{by_s}|{day}' + (f'|{rof_s}' if origin_s == 'suspected' else ''))}")

    have = deeds._one(conn, "MATCH (d:Deed {id: $id}) RETURN d.id", {"id": did})
    if have:
        for cid, role in cast:
            _allege(conn, cid, did, role)
        return did

    place_s = str(place_id or "")
    fort_s = str(fort_id or "")
    if not fort_s and place_s:
        fort_s = deeds._fort_of_place(conn, place_s) or ""
    county_s = ""
    if fort_s:
        try:
            from db import justice_engine as je
            county_s = je.county_of(conn, fort_s) or ""
        except Exception:
            county_s = ""
    if not county_s and (place_s or fort_s):
        county_s = deeds.county_of_place(conn, place_s or fort_s) or ""
    actor_id = next((c for c, r in cast if r == "actor"), cast[0][0])
    if not county_s and actor_id:
        county_s = deeds._home_county(conn, actor_id) or ""

    facts_list = [str(f) for f in (facts or ()) if f]
    crime_key, forum = deeds.law_of(conn, kind_s, facts_list, county_s, doers=[
        c for c, r in cast if r in ("actor", "partner")])
    victim_id = next((c for c, r in cast if r == "victim"), "")
    sev = int(deeds.severity_of(kind_s, crime_key))

    conn.execute(
        "CREATE (:Deed {id: $id, kind: $kind, place_id: $place, "
        "fort_id: $fort, county_id: $county, minute: $minute, "
        "since_year: $since, ongoing: $ongoing, crime_key: $crime, "
        "forum: $forum, victim_id: $victim, severity: $sev, "
        "facts: $facts, ref_id: $ref, punishment: '', absolved: false, "
        "absolved_by: '', origin: $origin, text: $text, "
        "since_text: '', end_minute: 0, part_of: $part, "
        "rumour: true, rumour_of: $rof, rumour_origin: $rorig, "
        "rumour_by: $rby, trail_data: ''})",
        {
            "id": did,
            "kind": kind_s,
            "place": place_s,
            "fort": fort_s,
            "county": county_s,
            "minute": minute,
            "since": 0,
            "ongoing": False,
            "crime": str(crime_key or ""),
            "forum": str(forum or ""),
            "victim": str(victim_id or ""),
            "sev": sev,
            "facts": ",".join(facts_list),
            "ref": str(ref_id or ""),
            "origin": "play",
            "text": "",
            "part": "",
            "rof": rof_s,
            "rorig": origin_s,
            "rby": by_s,
        })
    for cid, role in cast:
        _allege(conn, cid, did, role)
    return did


def plant(conn, maker, kind, alleged, *, minute=None, place_id="", fort_id="",
          facts=(), origin="planted"):
    """CREATE a claim (C5g-1, plan §4f.2): mint the tale and let its MAKER
    alone hold it ('did') - a claim not yet spoken, with no listener. Telling
    it is the existing tell path (justice_api.tell). Returns the deed id ('' when
    nothing could be minted)."""
    minute = int(deeds._now(conn) if minute is None else minute)
    rid = mint(conn, kind, alleged, origin=origin, by=maker, minute=minute,
               place_id=place_id, fort_id=fort_id, facts=facts)
    if rid and maker:
        deeds.learn(conn, maker, rid, "did", minute, feel=False, queue=False)
    return rid


def _has_trait(conn, cid: str, trait: str) -> bool:
    if not cid or not trait:
        return False
    row = deeds._one(
        conn,
        "MATCH (c:Character {id: $c}) "
        "RETURN c.visible_traits, c.hidden_traits",
        {"c": cid})
    if not row:
        return False
    traits = set((row[0] or []) + (row[1] or []))
    return trait in traits


def _knows_soul(conn, knower: str, target: str) -> bool:
    if not knower or not target or knower == target:
        return False
    if deeds._one(conn,
                  "MATCH (:Character {id: $a})-[:KNOWS_NAME]->"
                  "(:Character {id: $b}) RETURN 1",
                  {"a": knower, "b": target}):
        return True
    if deeds._one(conn,
                  "MATCH (:Character {id: $a})-[:HAS_MET]-"
                  "(:Character {id: $b}) RETURN 1",
                  {"a": knower, "b": target}):
        return True
    return False


def _known_set_of(conn, knower: str) -> set[str]:
    if not knower:
        return set()
    out = set()
    for (b,) in deeds._rows(
            conn,
            "MATCH (:Character {id: $a})-[:KNOWS_NAME]->(b:Character) "
            "RETURN b.id",
            {"a": knower}):
        if b and b != knower:
            out.add(b)
    for (b,) in deeds._rows(
            conn,
            "MATCH (:Character {id: $a})-[:HAS_MET]-(b:Character) "
            "RETURN b.id",
            {"a": knower}):
        if b and b != knower:
            out.add(b)
    return out


def _place_and_fort_of_soul(conn, cid: str) -> tuple[str, str]:
    """Return `(loc_id, fort_or_place_id)` for `cid` by walking CONTAINS up
    in Python (Kuzu Law 3: LOCATED_IN does not nest; CONTAINS does)."""
    if not cid:
        return "", ""
    row = deeds._one(
        conn,
        "MATCH (c:Character {id: $c})-[:LOCATED_IN]->(l:LocationNode) "
        "RETURN l.id ORDER BY l.id LIMIT 1",
        {"c": cid})
    loc = (row[0] if row else "") or ""
    if not loc:
        return "", ""
    parent = {}
    for p, ch in deeds._rows(
            conn,
            "MATCH (p:LocationNode)-[:CONTAINS]->(c:LocationNode) "
            "RETURN p.id, c.id ORDER BY p.id, c.id"):
        parent.setdefault(ch, p)
    place_types = {r[0]: (r[1] or "") for r in deeds._rows(
        conn, "MATCH (l:LocationNode) RETURN l.id, l.type")}
    cur = loc
    settled = ""
    top = loc
    for _hop in range(8):
        if not cur:
            break
        top = cur
        if place_types.get(cur) in _PLACE_TYPES:
            settled = cur
            break
        cur = parent.get(cur, "")
    return loc, (settled or top)


def _household_of(conn, actor_id: str, fallback_fort: str = "") -> set[str]:
    """Living, non-placeholder, non-player souls of `actor_id`'s household:
    the residents of the fortification the actor belongs to
    (household_roles.fort_of / _fort_resident_ids - the shared helpers; the
    first build called a nonexistent roster.household_members and walked the
    whole CONTAINS tree per call - orchestrator, W6a audit)."""
    from db import household_roles as _hr
    fort = _hr.fort_of(conn, actor_id) or fallback_fort
    if not fort:
        return set()
    ids = set(_hr._fort_resident_ids(conn, fort) or ())
    if not ids:
        return set()
    keep = {r[0] for r in deeds._rows(
        conn,
        "MATCH (c:Character) WHERE c.id IN $ids "
        "AND coalesce(c.is_dead, false) = false "
        "AND coalesce(c.is_placeholder, false) = false "
        "AND NOT 'Player' IN c.roles RETURN c.id",
        {"ids": sorted(ids)})}
    keep.discard(actor_id)
    return keep


def maybe_garble(conn, teller, hearer, deed, day_ord):
    """Daily-pass garble hook: when `teller` passes a crime-side `deed` to
    `hearer` on `day_ord`, with keyed odds `GARBLE_ODDS = 0.04` (x2 when
    `teller` has `Drunkard` — `prompt_ring/prompt_12.txt` "Visible Traits"
    loose tongue), mint and return a garbled rumour swapping the actor for
    another soul of the true actor's household whom `teller` knows
    (`HAS_MET` or `KNOWS_NAME`). Returns the true deed id when no garble
    occurs."""
    from db import word_spread
    if isinstance(deed, str):
        deed = deeds.get(conn, deed)
    if not isinstance(deed, dict):
        return ""
    true_id = str(deed.get("id") or "")
    if not true_id or not teller or not hearer:
        return true_id

    pub = word_spread._publicity(deed)
    shameful = deeds.is_shameful(deed)
    if not word_spread._is_crime_side(deed, pub, shameful):
        return true_id

    odds = float(GARBLE_ODDS)
    if odds <= 0.0:
        return true_id
    if _has_trait(conn, teller, "Drunkard"):
        odds = min(1.0, odds * 2.0)
    if odds < 1.0:
        roll = _h01(f"garble|{int(day_ord)}|{teller}|{hearer}|{true_id}")
        if roll >= odds:
            return true_id

    full_deed = deeds.get(conn, true_id) or deed
    cast = deeds.cast_of(conn, full_deed)
    if not cast:
        return true_id
    actor_idx = next((i for i, (_c, r) in enumerate(cast) if r == "actor"), 0)
    true_actor, actor_role = cast[actor_idx]
    if not true_actor:
        return true_id

    fallback_fort = (full_deed.get("fort_id")
                     or deeds._fort_of_place(conn, full_deed.get("place_id") or "")
                     or "")
    house = _household_of(conn, true_actor, fallback_fort=fallback_fort)
    if not house:
        return true_id
    known_to_teller = _known_set_of(conn, teller)
    exclude = {true_actor, teller, hearer} | {c for c, _r in cast}
    candidates = sorted(
        (house & known_to_teller) - exclude,
        key=lambda c: (
            _h01(f"garble_who|{int(day_ord)}|{teller}|{hearer}|{true_id}|{c}"),
            c))
    if not candidates:
        return true_id

    new_actor = candidates[0]
    new_cast = list(cast)
    new_cast[actor_idx] = (new_actor, actor_role)
    root_id = ((full_deed.get("rumour_of") or true_id)
               if full_deed.get("rumour") else true_id)
    rid = mint(
        conn,
        full_deed.get("kind") or "",
        new_cast,
        origin="garbled",
        by=teller,
        rumour_of=root_id,
        minute=int(day_ord) * 1440,
        place_id=full_deed.get("place_id") or "",
        fort_id=full_deed.get("fort_id") or "",
        facts=full_deed.get("facts") or (),
        ref_id=full_deed.get("ref_id") or "",     # FR11a N4: a garbled telling keeps what it was done on
    )
    return rid or true_id


def _inventable_kinds() -> list[str]:
    """Catalogue kinds whose publicity is 'private', which are shameful, and
    which have an actor role."""
    out = []
    for k, sp in deed_catalog.CATALOG.items():
        if sp.publicity != "private" or not sp.shame or not sp.render_line:
            continue
        roles = sp.roles or ("actor",)   # a legacy kind: every deed has an actor (FamilySpec has no roles)
        if roles and "actor" in roles:
            out.append(k)
    out.sort()
    return out


def is_adult(dob, now_min):
    """Is a soul born `dob` (a date, or None when unrecorded - read as an adult) ADULT_AGE+ at now_min?"""
    if dob is None:
        return True
    try:
        from db import drama_engine as _de
        day = _de.date_of_abs(int(now_min))
        age = day.year - dob.year - ((day.month, day.day) < (dob.month, dob.day))
        return age >= ADULT_AGE
    except Exception:
        return True


def tale_info(conn, cids, now_min):
    """One bulk read for tale candidates: {cid: {'name','roles','adult','gender','spouse'}} - living,
    non-placeholder, non-Player souls only (the dead and the player are never a tale's target)."""
    ids = sorted({c for c in cids if c})
    if not ids:
        return {}
    out = {}
    for cid, name, roles, dob, gender in deeds._rows(
            conn, "MATCH (c:Character) WHERE c.id IN $ids AND NOT coalesce(c.is_dead, false) "
                  "AND NOT coalesce(c.is_placeholder, false) AND NOT 'Player' IN c.roles "
                  "RETURN c.id, c.name, c.roles, c.dob, c.gender ORDER BY c.id", {"ids": ids}):
        out[cid] = {"name": name or "", "roles": set(roles or []), "adult": is_adult(dob, now_min),
                    "gender": str(gender or "").strip().lower()[:1], "spouse": False}
    if out:
        for (a,) in deeds._rows(
                conn, "MATCH (a:Character)-[:MARRIED_TO]-(b:Character) WHERE a.id IN $ids "
                      "AND NOT coalesce(b.is_dead, false) RETURN DISTINCT a.id ORDER BY a.id",
                {"ids": sorted(out)}):
            if a in out:
                out[a]["spouse"] = True
    return out


def plausible_kinds(conn, target, kinds=None, now_min=None, info=None):
    """C5g-2b: the tale keys a tale about `target` could stick to - never a child, never the dead
    or the player (-> []). Embezzlement / false stewardship need an office over coin (OFFICE_ROLES);
    a market wrong (TRADE_KINDS) a soul who trades (TRADE_ROLES); 'adultery' (BED_TALES) a wed
    adult, 'fornication' an unwed one; never a kind in _NO_TALE_KINDS. `info` is tale_info's row for
    him when the caller already holds it. Sorted; [] when nothing fits."""
    if not target:
        return []
    now_min = int(deeds._now(conn) if now_min is None else now_min)
    if info is None:
        info = tale_info(conn, [target], now_min).get(target)
    if not info or not info["adult"]:
        return []
    roles = info["roles"]
    base = list(_inventable_kinds() if kinds is None else kinds)
    out = []
    for k in base:
        if k in _NO_TALE_KINDS or k in BED_TALES:     # the bed tales are added below, one by his marriage
            continue
        if k in ("embezzlement", "false_stewardship") and not (roles & set(OFFICE_ROLES)):
            continue
        if k in TRADE_KINDS and not (roles & set(TRADE_ROLES)):
            continue
        out.append(k)
    if kinds is None or "adultery" in kinds or "fornication" in kinds:
        out.append("adultery" if info["spouse"] else "fornication")
    return sorted(set(out))


def tale_plan(conn, target, key, now_min, salt="", info=None, _partners={}):
    """The deed a tale of `key` about `target` plants: (deed_kind, facts, cast, partner_cid) or None
    when it has none to name. A bed tale alleges a PARTNER too - a living, unmarried-to-him adult of the
    other sex the target has met, picked by a keyed hash (`salt`)."""
    spec = BED_TALES.get(key)
    if spec is None:
        return (key, (), [(target, "actor")], "")
    now_min = int(now_min)
    info = info or tale_info(conn, [target], now_min).get(target)
    if not info:
        return None
    kk = (id(conn), target, now_min // 1440)
    pool = _partners.get(kk)
    if pool is None:
        spouses = {r[0] for r in deeds._rows(
            conn, "MATCH (a:Character {id: $c})-[:MARRIED_TO]-(b:Character) RETURN b.id", {"c": target})}
        pool = []
        for pid, g, dob in deeds._rows(
                conn, "MATCH (a:Character {id: $c})-[:HAS_MET]-(b:Character) WHERE b.id <> $c "
                      "AND NOT coalesce(b.is_dead, false) AND NOT coalesce(b.is_placeholder, false) "
                      "AND NOT 'Player' IN b.roles RETURN DISTINCT b.id, b.gender, b.dob ORDER BY b.id",
                {"c": target}):
            sx = str(g or "").strip().lower()[:1]
            if pid in spouses or not is_adult(dob, now_min) or not sx or sx == info["gender"] or not info["gender"]:
                continue
            pool.append(pid)
        if len(_partners) > 64:
            _partners.clear()
        _partners[kk] = pool
    if not pool:
        return None
    partner = pool[zlib.crc32(f"tale_partner|{salt}|{target}".encode()) % len(pool)]
    kind, facts = spec
    return (kind, tuple(facts), [(target, "actor"), (partner, second_role_of(kind))], partner)


def tale_budget_open(conn, keep_id, now_min):
    """C5g-2b: has this keep room for one more invented tale - none made in it within
    TALE_BUDGET_DAYS (read off the invented Deeds themselves: persisted, nothing new to save).
    ONE key: the MAKER's keep; a maker with no keep has no budget (False - he makes no tale)."""
    if not keep_id:
        return False
    lo = int(now_min) - TALE_BUDGET_DAYS * 1440
    return not deeds._one(
        conn, "MATCH (d:Deed) WHERE coalesce(d.rumour, false) = true "
              "AND coalesce(d.rumour_origin, '') = 'invented' AND d.minute >= $lo "
              "AND (d.fort_id = $k OR d.place_id = $k) RETURN d.id ORDER BY d.id LIMIT 1",
        {"lo": lo, "k": keep_id})


def _player_counties(conn):
    """The counties that are the player's own (recognition.seat_counties); an empty set when none."""
    try:
        from db import recognition, word
        pid = word._player(conn)
        return set(recognition.seat_counties(conn, pid)) if pid else set()
    except Exception:
        return set()


def invent_daily(conn, day_ord, souls=None, place_of_soul=None, county_of=None):
    """At the start of `word_spread.daily_pass`: a soul in `souls` with the
    `Deceitful` trait (`backend/db/soul.py:252`: "You agree warmly, wear
    smiles as armor, and mean none of it." — NOT `Vengeful`, `soul.py:251`)
    whose `OPINION_OF` some soul it knows is `<= -60`, with keyed daily odds
    `INVENT_ODDS = 0.01`, invents at most one private shameful rumour per 90
    days and holds it via `'did'`."""
    deeds.configure(conn)
    odds = float(INVENT_ODDS)
    if odds <= 0.0:
        return []
    day_ord = int(day_ord)
    now_min = day_ord * 1440
    if souls is None:
        soul_ids = [r[0] for r in deeds._rows(
            conn,
            "MATCH (c:Character) WHERE NOT coalesce(c.is_dead, false) "
            "AND NOT coalesce(c.is_placeholder, false) "
            "AND NOT 'Player' IN c.roles "
            "RETURN c.id ORDER BY c.id")]
    else:
        soul_ids = sorted({str(s) for s in souls if s})
    if not soul_ids:
        return []

    live_ids, deceitful_set = [], set()
    for cid, vis, hid in deeds._rows(
            conn,
            "MATCH (c:Character) WHERE c.id IN $ids "
            "AND NOT coalesce(c.is_dead, false) "
            "AND NOT coalesce(c.is_placeholder, false) "
            "AND NOT 'Player' IN c.roles "
            "RETURN c.id, c.visible_traits, c.hidden_traits ORDER BY c.id",
            {"ids": soul_ids}):
        live_ids.append(cid)
        if "Deceitful" in set((vis or []) + (hid or [])):
            deceitful_set.add(cid)
    jealous_rivals = {}
    if live_ids:
        try:
            from db import jealousy_heat as _jh
            jealous_rivals = _jh.burning_rival_heats(conn, live_ids, today=day_ord)
        except Exception as exc:
            print(f"[rumours] jealousy rival_heats skipped: {exc}")
    candidates = sorted(deceitful_set | set(jealous_rivals))
    if not candidates:
        return []

    lo_min = now_min - INVENT_COOLDOWN_DAYS * 1440
    hi_min = now_min + 1439
    recent_by = {
        r[0] for r in deeds._rows(
            conn,
            "MATCH (d:Deed) WHERE coalesce(d.rumour, false) = true "
            "AND d.rumour_by IN $ids "
            "AND coalesce(d.rumour_origin, '') = 'invented' "
            "AND d.minute >= $lo AND d.minute <= $hi "
            "RETURN d.rumour_by",
            {"ids": candidates, "lo": lo_min, "hi": hi_min})
        if r and r[0]
    }

    kinds = _inventable_kinds()
    if not kinds:
        return []
    # SCOPE (C5g-2b / Pillar 5): player counties + capped AI courts.
    try:
        from db import ai_courts
        pcounties = ai_courts.active_court_counties(conn)
    except Exception:
        pcounties = _player_counties(conn)
    if not pcounties:
        return []

    minted = []
    for inventor in candidates:
        if inventor in recent_by:
            continue
        jr = jealous_rivals.get(inventor) or {}
        eff_odds = 1.0 if odds >= 1.0 else (max(odds, float(JEALOUS_INVENT_ODDS)) if jr else odds)
        if eff_odds < 1.0:
            roll = _h01(f"invent|{day_ord}|{inventor}")
            if roll >= eff_odds:
                continue
        if place_of_soul is not None:
            keep = place_of_soul.get(inventor) or ""
            co = (county_of or {}).get(keep, "")
            if keep and not co:
                try:
                    from db import justice_engine as _je_ru
                    co = _je_ru.county_of(conn, keep) or ""
                except Exception:
                    co = ""
        else:
            loc, place = _place_and_fort_of_soul(conn, inventor)
            keep = place or loc
            try:
                from db import justice_engine as _je_ru
                co = _je_ru.county_of(conn, keep) if keep else ""
            except Exception:
                co = ""
        if not keep or co not in pcounties or not tale_budget_open(conn, keep, now_min):
            continue
        mk = tale_info(conn, [inventor], now_min).get(inventor)
        if not mk or not mk["adult"]:
            continue
        known = _known_set_of(conn, inventor)
        targets = [r for r in sorted(
            (r for r in jr if r and r != inventor and r in known),
            key=lambda r: (-int(jr[r]), _h01(f"invent_tgt|{day_ord}|{inventor}|{r}"), r))]
        if inventor in deceitful_set:
            op_rows = deeds._rows(
                conn,
                "MATCH (a:Character {id: $a})-[r:OPINION_OF]->(b:Character) "
                "WHERE r.score <= $mx AND NOT coalesce(b.is_dead, false) "
                "AND NOT coalesce(b.is_placeholder, false) "
                "RETURN b.id, r.score ORDER BY r.score, b.id",
                {"a": inventor, "mx": int(INVENT_OPINION_MAX)})
            known_rows = [(b, int(sc or 0)) for b, sc in op_rows
                          if b and b != inventor and b in known and b not in targets]
            known_rows.sort(
                key=lambda item: (
                    item[1],
                    _h01(f"invent_tgt|{day_ord}|{inventor}|{item[0]}"),
                    item[0]))
            targets.extend(b for b, _sc in known_rows)
        if not targets:
            continue
        target, plan = "", None
        for cand_t in targets:
            fit = plausible_kinds(conn, cand_t, None, now_min)
            if not fit:
                continue
            k0 = zlib.crc32(f"invent_kind|{day_ord}|{inventor}|{cand_t}".encode()) % len(fit)
            for i_k in range(len(fit)):        # the first keyed kind that has a deed to plant
                plan = tale_plan(conn, cand_t, fit[(k0 + i_k) % len(fit)], now_min,
                                 salt=f"{day_ord}|{inventor}")
                if plan:
                    target = cand_t
                    break
            if plan:
                break
        if not plan:
            continue
        kind, facts, cast, _partner = plan
        rid = mint(
            conn,
            kind,
            cast,
            origin="invented",
            by=inventor,
            rumour_of="",
            minute=now_min,
            place_id="",
            fort_id=keep,
            facts=facts,
        )
        if rid:
            deeds.learn(conn, inventor, rid, "did", now_min,
                        feel=False, queue=False)
            recent_by.add(inventor)
            minted.append(rid)
    return minted


def mint_slander(conn, rumour_id, minute=None):
    """Mint and return the `slander` deed id for an `'invented'` or `'planted'`
    rumour (`actor = rumour_by`, `victim = alleged actor`); returns `None` for
    a `'garbled'` rumour (a slip is no slander) or a non-rumour."""
    deeds.configure(conn)
    d = (rumour_id if isinstance(rumour_id, dict)
         else deeds.get(conn, str(rumour_id or "")))
    if not d or not d.get("rumour"):
        return None
    rid = str(d.get("id") or "")
    origin = str(d.get("rumour_origin") or "").strip()
    if origin not in ("invented", "planted"):
        return None
    slanderer = str(d.get("rumour_by") or "").strip()
    cast = deeds.cast_of(conn, d)
    victim = (next((c for c, r in cast if r == "actor"), "")
              or (cast[0][0] if cast else ""))
    if not slanderer or not victim or slanderer == victim:
        return None
    if minute is None:
        minute = int(d.get("minute") or deeds._now(conn) or 0)
    sid = f"deed_slander_{deeds.h(f'slander|{rid}|{slanderer}|{victim}')}"
    return deeds.record(
        conn,
        "slander",
        slanderer,
        victim_id=victim,
        place_id=d.get("place_id") or "",
        fort_id=d.get("fort_id") or "",
        county_id=d.get("county_id") or "",
        minute=int(minute),
        ref_id=rid,
        deed_id=sid,
    )


# CASES C7a: LAZY SUSPICION. A soul who knows a deed was done but not by whom may voice who he THINKS did it.
# Computed on demand (never stored), minted ONCE as a rumour with origin `suspected` only when voiced.
# `suspected` is NOT slander: mint_slander passes only 'invented' / 'planted', so no maker is ever branded;
# like a garbled slip it is a guess, and an inquiry traces it back to the guesser (rumour_by).
SUSPECT_OPINION_MAX = -20        # he dislikes him this much (or a rival)
SUSPECT_LORD_OPINION_MAX = -40   # ... the lord, this much


def suspect_for(conn, cid, deed):
    """The ONE soul `cid` suspects of `deed` (a deed id), or '' - a soul he KNOWS by name (HAS_MET /
    KNOWS_NAME), living, adult, not himself, not the player unless he dislikes the lord (<= -40), for whom
    the deed's OWN kind could be his (any living adult could do a theft, a housebreak, an assault or a
    killing; never the deed's victim, never a bed deed; an office wrong wants an office, a market wrong a
    trade), whom he dislikes (OPINION_OF <= -20, or a rival).
    The most disliked wins; a keyed hash (holder, deed) breaks near-ties, so the same soul always suspects
    the same man. '' when no one fits. Never raises."""
    try:
        d = deeds.get(conn, str(deed or ""))
        if not cid or not d:
            return ""
        kind = str(d.get("kind") or "")
        now_min = int(deeds._now(conn))
        score = {b: int(sc) for b, sc in deeds._rows(
            conn, "MATCH (a:Character {id: $a})-[r:OPINION_OF]->(b:Character) WHERE r.score <= $mx "
                  "RETURN b.id, r.score ORDER BY r.score, b.id", {"a": cid, "mx": SUSPECT_OPINION_MAX})}
        for (b,) in deeds._rows(
                conn, "MATCH (a:Character {id: $a})-[:IS_RIVAL]-(b:Character) RETURN DISTINCT b.id ORDER BY b.id",
                {"a": cid}):
            score[b] = min(score.get(b, 0), SUSPECT_OPINION_MAX)
        score.pop(cid, None)
        if not score:
            return ""
        ids = sorted(score)
        known = {r[0] for r in deeds._rows(
            conn, "MATCH (:Character {id: $a})-[:KNOWS_NAME]->(b:Character) WHERE b.id IN $ids RETURN b.id",
            {"a": cid, "ids": ids})}
        known |= {r[0] for r in deeds._rows(
            conn, "MATCH (:Character {id: $a})-[:HAS_MET]-(b:Character) WHERE b.id IN $ids RETURN b.id",
            {"a": cid, "ids": ids})}
        if not known:
            return ""
        info = tale_info(conn, sorted(known), now_min)        # the living adult, never the player
        for b, roles in deeds._rows(
                conn, "MATCH (b:Character) WHERE b.id IN $ids AND 'Player' IN b.roles "
                      "AND NOT coalesce(b.is_dead, false) RETURN b.id, b.roles ORDER BY b.id",
                {"ids": sorted(known)}):
            if score.get(b, 0) <= SUSPECT_LORD_OPINION_MAX:    # the lord, only when he is held in real contempt
                info[b] = {"name": "", "roles": set(roles or []), "adult": True, "gender": "", "spouse": False}
        if kind in BED_TALES or kind in ("intimacy", "tenderness"):
            return ""                        # a bed deed is never guessed at
        spared = {str(d.get("victim_id") or "")} | {c for c, r in deeds.involved(conn, str(deed)) if r == "victim"}
        fits = []
        for b in sorted(info):
            roles = info[b]["roles"]
            if b in spared or not info[b]["adult"] or cid == b:
                continue
            if kind in ("embezzlement", "false_stewardship") and not (roles & set(OFFICE_ROLES)):
                continue
            if kind in TRADE_KINDS and not (roles & set(TRADE_ROLES)):
                continue
            fits.append((score[b], b))
        if not fits:
            return ""
        fits.sort()
        near = [b for s, b in fits if s <= fits[0][0] + 10]
        return near[int(_h01(f"suspect|{cid}|{deed}") * len(near)) % len(near)]
    except Exception as exc:
        print(f"[suspect] suspect_for skipped for {cid}: {exc}")
        return ""


def mint_suspected(conn, holder, deed, suspect, minute=None):
    """The `suspected` tale of (`deed`, `suspect`): REUSED when one stands (one burglary heard by twenty
    souls must not mint twenty rumour deeds), else minted once - alleged the suspect, the deed's kind,
    rumour_of the deed, by the holder, who comes to hold it ('did', as `plant` leaves its maker). Returns
    its id, '' when nothing could be minted. The tale keeps the deed's victim and ref_id; the guesser holds it
    via 'pieced' (his own guess, believed - never 'did', which would read as certain)."""
    d = deeds.get(conn, str(deed or ""))
    if not d or not holder or not suspect:
        return ""
    minute = int(deeds._now(conn) if minute is None else minute)
    row = deeds._one(
        conn, "MATCH (:Character {id: $s})-[:ALLEGED_IN]->(r:Deed) WHERE coalesce(r.rumour, false) = true "
              "AND r.rumour_of = $d AND coalesce(r.rumour_origin, '') = 'suspected' "
              "RETURN r.id ORDER BY r.id", {"s": suspect, "d": str(deed)})
    cast = [(suspect, "actor")] + ([(d["victim_id"], "victim")]
                                   if d.get("victim_id") and d["victim_id"] != suspect else [])
    rid = row[0] if row else mint(
        conn, d.get("kind"), cast, origin="suspected", by=holder, rumour_of=str(deed),
        minute=minute, place_id=d.get("place_id") or "", fort_id=d.get("fort_id") or "",
        facts=tuple(d.get("facts") or ()), ref_id=d.get("ref_id") or "")
    if rid and not deeds._one(
            conn, "MATCH (:Character {id: $c})-[:KNOWS_DEED]->(r:Deed {id: $r}) RETURN 1",
            {"c": holder, "r": rid}):
        deeds.learn(conn, holder, rid, "pieced", minute, feel=False, queue=False, belief="believed")
    return rid or ""
