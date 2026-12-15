"""Edge Memories 2.0 — Deep, asymmetric shared history between characters.

This module builds the bidirectional, KV-cache-friendly prompt and extracts
full character cards (with complete trait descriptions, likes, dislikes, wounds,
and secrets), thin cards for kin/peers, and local realm sites.
"""
import json
import os
import re
import time
import datetime
import random
from concurrent.futures import ThreadPoolExecutor, as_completed
from typing import Dict, Any, List, Optional, Tuple

_HERE = os.path.dirname(os.path.abspath(__file__))
_TRAITS_PATH = os.path.join(_HERE, "traits.json")

_TRAIT_DESCRIPTIONS = None


def load_trait_descriptions() -> Dict[str, str]:
    """Load trait descriptions from traits.json."""
    global _TRAIT_DESCRIPTIONS
    if _TRAIT_DESCRIPTIONS is None:
        try:
            with open(_TRAITS_PATH, "r", encoding="utf-8") as f:
                data = json.load(f)
                _TRAIT_DESCRIPTIONS = dict(data.get("descriptions") or {})
        except Exception:
            _TRAIT_DESCRIPTIONS = {}
    return _TRAIT_DESCRIPTIONS


def trait_with_desc(t: str) -> str:
    """Format a trait name with its period behavior description."""
    descs = load_trait_descriptions()
    if t in descs:
        return f"{t} ({descs[t]})"
    return t


def _pronouns(gender: Optional[str]) -> Dict[str, str]:
    is_fem = bool(gender and str(gender).strip().lower().startswith("f"))
    return {
        "gender": "Female" if is_fem else "Male",
        "subject": "she" if is_fem else "he",
        "object": "her" if is_fem else "him",
        "possessive": "her" if is_fem else "his",
        "Subject": "She" if is_fem else "He",
    }


def _secret_entries(secret_raw: Any) -> List[Dict[str, Any]]:
    """The canonical entries, for the shared-secret filter (`with`/`known_to`)."""
    from db import secret_store
    try:
        return secret_store.load(secret_raw)
    except Exception:
        return []


def _clean_secret(secret_raw: Any) -> str:
    """Every secret this soul holds, as readable text.

    `db/secret_store.py` is the ONE door on `Character.secret` — it knows the
    column carries a JSON array now and a bare string in older worlds, and its
    `joined` deliberately shows ALL of them (a reader that shows one of three
    is lying by omission). A second hand-rolled parser here would drift.
    """
    from db import secret_store
    return secret_store.joined(secret_raw) or "None"


def build_full_character_card(conn, cid: str, game_date: Optional[datetime.date] = None) -> Optional[Dict[str, Any]]:
    """Build a complete, transparent character card with no hidden fields.
    
    Includes:
    - ID, Name, Gender, Pronouns, Exact Age
    - Role, Titles, Station
    - Visible Traits (with full behavioral descriptions from traits.json)
    - Hidden Traits (with full behavioral descriptions)
    - Admired Values
    - Goals
    - Scandalous Secret (exact text)
    - Likes and Dislikes (from soul sheet)
    - Emotional Wound (from soul sheet)
    - Physical Appearance & Physique
    - Clothing
    - Faith (and Secret Faith if any)
    """
    row = conn.execute("""
        MATCH (c:Character {id: $cid})
        RETURN c.id, c.name, c.gender, c.dob, c.roles, c.visible_traits,
               c.hidden_traits, c.values, c.goals, c.soul,
               c.physical_description, c.clothing, c.physique, c.is_noble
    """, {"cid": cid})
    
    if not row.has_next():
        return None
    r = row.get_next()
    
    dob = r[3]
    if isinstance(dob, datetime.datetime):
        dob = dob.date()
    cur_year = game_date.year if game_date else 1066
    age = 30
    if game_date and dob:
        age = game_date.year - dob.year - ((game_date.month, game_date.day) < (dob.month, dob.day))
    elif dob:
        age = cur_year - dob.year
        
    p = _pronouns(r[2])
    
    # Titles held. The BARE title, and nothing more: the reign gloss that used
    # to hang off it invented a succession out of any dead parent — a mother
    # who never held the title, a lord whose seat came by grant or conquest —
    # and the model then wrote that fiction into both perspectives.
    titles = []
    t_res = conn.execute("MATCH (c:Character {id: $cid})-[:HOLDS_TITLE]->(t:TitleNode) RETURN t.name", {"cid": cid})
    while t_res.has_next():
        tname = t_res.get_next()[0]
        titles.append(tname)
        
    # Roles & Station
    roles = list(r[4] or [])
    from db.masked_presence import station_role
    active_role = station_role(roles, fallback=("Noble Courtier" if r[13] else "Commoner"),
                               conn=conn, cid=cid)
    
    # Visible and Hidden traits with descriptions
    v_traits = [trait_with_desc(t) for t in (r[5] or []) if t]
    h_traits = [trait_with_desc(t) for t in (r[6] or []) if t]
    values = list(r[7] or [])
    goals = list(r[8] or [])
    # The soul's secrets are Deeds (db/deeds.py): read through the one door.
    from db import secret_store
    secret_list = secret_store.read(conn, cid)
    secret = _clean_secret(secret_list)

    # Soul sheet (likes, dislikes, wound)
    likes = []
    dislikes = []
    wound = None
    voice = public_face = private_face = ""
    if r[9]:
        try:
            sheet = json.loads(r[9]) if isinstance(r[9], str) else r[9]
            if isinstance(sheet, dict):
                likes = list(sheet.get("likes") or [])
                dislikes = list(sheet.get("dislikes") or [])
                wound = sheet.get("wound")
                # HOW THEY SPEAK AND WHAT THEY SHOW (recollection warmth,
                # 2026-10-20). The card used to omit these three, so every
                # rememberer narrated in the same brooding register. Strings
                # only; a missing key is an omitted line, never "None".
                voice = str(sheet.get("voice") or "").strip()
                public_face = str(sheet.get("public_face") or "").strip()
                private_face = str(sheet.get("private_face") or "").strip()
        except Exception:
            pass

    # Appearance & Clothing
    appearance = r[10] or ""
    clothing = r[11] or "Period-appropriate medieval attire."
    
    # Religion via FOLLOWS_RELIGION
    rel_row = conn.execute("MATCH (c:Character {id: $cid})-[:FOLLOWS_RELIGION]->(r:ReligionNode) RETURN r.name", {"cid": cid})
    rel_name = rel_row.get_next()[0] if rel_row.has_next() else "Catholic"
    
    secret_rel_name = None
    # Check secret religion if present
    try:
        srel_row = conn.execute("MATCH (c:Character {id: $cid})-[:SECRETLY_FOLLOWS]->(r:ReligionNode) RETURN r.name", {"cid": cid})
        if srel_row.has_next():
            secret_rel_name = srel_row.get_next()[0]
    except Exception:
        pass

    # WHAT THE SOUL ALREADY REMEMBERS. The whole-soul call at genesis writes
    # two dated `long_term` memories per soul BEFORE this engine runs, and the
    # prompt there makes one of them the doing of the secret — so a two-way
    # holder's memory already names the partner and a year. Earth 12
    # (2026-09-05): Basilia remembered a hayloft after a harvest feast while
    # the shared history was written blind to it. The pair prompt is handed
    # these as fixed events so the two accounts stand on the same years.
    #
    # `narrative` (the five-sentence perspective, Long Memories 2.0) is read
    # alongside so _memories_naming can find the other soul in prose the one
    # line does not carry — but ONLY `text` is ever handed to a prompt. The
    # column is LAZY: a world forged before it existed has no such column, so
    # the row is length-guarded rather than indexed blind.
    long_memories = []
    _lm_q = ("MATCH (c:Character {id: $cid})-[:HAS_MEMORY]->(m:MemoryNode {memory_type: 'long_term'}) "
             "RETURN m.subjective_summary, m.current_date%s ORDER BY m.current_date, m.id")
    for _cols in (", m.narrative", ""):
        # A LAZY COLUMN NEEDS ITS OWN FALLBACK QUERY. Naming a column that does
        # not exist is a Binder error, and swallowing it here would leave the
        # pair prompt with NO fixed events at all — the very blindness earth 12
        # was about. So the narrative-less shape is tried in turn.
        try:
            lm = conn.execute(_lm_q % _cols, {"cid": cid})
            rows = []
            while lm.has_next():
                rows.append(lm.get_next())
        except Exception:
            continue
        for row in rows:
            txt, mdate = row[0], row[1]
            narr = row[2] if len(row) > 2 else None
            if isinstance(mdate, datetime.datetime):
                mdate = mdate.date()
            if txt:
                long_memories.append({"text": str(txt),
                                      "narrative": str(narr) if narr else "",
                                      "year": (mdate.year if mdate else None)})
        break

    # THE MARRIAGE, STATED EITHER WAY (2026-10-19). With no line for it the
    # history invented one: an unwed duchess recalled her mother "marrying me
    # off in 1064" (blackmere). A wedding is public, so it rides the exterior
    # card too. WIDOW_OF is a lazy table a gen child may not have yet.
    # At world-gen a dead spouse still sits on MARRIED_TO (death_engine's
    # startup audit moves it to WIDOW_OF only at server boot), so the dead
    # are sorted by is_dead, never by the edge alone.
    spouses, late_spouses = [], []
    for _rel in ("MARRIED_TO", "WIDOW_OF"):
        try:
            _sr = conn.execute(f"MATCH (c:Character {{id: $cid}})-[:{_rel}]-(x:Character) "
                               "RETURN DISTINCT x.name, coalesce(x.is_dead, false) "
                               "ORDER BY x.name", {"cid": cid})
            while _sr.has_next():
                _n, _dead = _sr.get_next()
                if not _n:
                    continue
                _into = late_spouses if (_dead or _rel == "WIDOW_OF") else spouses
                if str(_n) not in _into:
                    _into.append(str(_n))
        except Exception:
            pass

    return {
        "id": r[0],
        "name": r[1],
        "long_memories": long_memories,
        "spouses": spouses,
        "late_spouses": late_spouses,
        "gender": p["gender"],
        "pronoun": p["subject"],
        "pronoun_object": p["object"],
        "pronoun_possessive": p["possessive"],
        "age": age,
        "dob": str(dob) if dob else "Unknown",
        "station_role": active_role,
        "roles": roles,
        "titles": titles,
        "is_noble": bool(r[13]),
        "appearance": appearance,
        "clothing": clothing,
        "faith": rel_name,
        "faith_code": _faith_code(rel_name),
        "secret_faith": secret_rel_name,
        "visible_traits": v_traits,
        "hidden_traits": h_traits,
        "values": values,
        "goals": goals,
        "secret": secret,
        "secret_entries": _secret_entries(secret_list),
        "likes": likes,
        "dislikes": dislikes,
        "wound": wound,
        "voice": voice,
        "public_face": public_face,
        "private_face": private_face,
        "their_dead": their_dead_lines(conn, cid, roles, game_date=game_date,
                                       born_year=(dob.year if dob else None)),
    }


def _faith_code(rel_name: str) -> str:
    """The faith's moral code and holy names (religion_catalog), indented
    under the card's Faith line; '' for a faith the catalog does not know."""
    try:
        from db import religion_catalog
        # An unknown name resolves to Catholicism (resolve_id's default) —
        # which would hand a stranger faith Rome's code. Named faiths only.
        if rel_name not in religion_catalog._NAME_TO_ID:
            return ""
        block = religion_catalog.faith_moral_block(rel_name) or ""
    except Exception:
        return ""
    return "\n".join("  " + ln.strip() for ln in block.splitlines() if ln.strip())


def format_card_text(card: Dict[str, Any], interior: bool = True) -> str:
    """One soul as text. `interior=True` is the soul whole — the REMEMBERER
    whose memory is being written. `interior=False` is the soul as another
    person can SEE them: face, dress, station, bearing, the habits anyone at
    the same table would notice. Secret, secret faith, hidden traits, the old
    wound, ambitions and admired values are the inside of a person and stay
    out of the exterior card — that split, not a prose instruction, is what
    keeps one soul's secret out of another's memory (the earth-6 leak of
    2026-09-02 came from both secrets riding one prompt).
    """
    # THE BIRTH YEAR RIDES WITH THE AGE. Given ages alone and told to count
    # back, the model miscounted in three of three tellings on earth-13
    # (2026-09-05): a sister of fourteen was "ten" in 1064, the count of
    # eighteen was "fifteen" in 1061 and "fourteen" in 1064. A subtraction
    # from a birth year is the one sum it gets right.
    born = ""
    if card.get("dob") and card["dob"] != "Unknown":
        born = f", born {str(card['dob'])[:4]}"
    lines = [f"{card['name']} — {card['station_role']}, {card['gender']}, aged {card['age']}{born}"]
    if card.get("titles"):
        lines.append(f"  * Titles: {'; '.join(card['titles'])}")
    lines.append(f"  * Faith: {card['faith']}")
    if card.get("spouses"):
        lines.append(f"  * Married to: {' and '.join(card['spouses'])}")
    elif card.get("late_spouses"):
        lines.append(f"  * Widowed: once married to {' and '.join(card['late_spouses'])}; not married now")
    elif "spouses" in card:
        lines.append("  * Has never married")
    # THE FAITH IN ITS OWN WORDS, for the rememberer. A bare faith name let
    # the model write a Slavic pagan's affair as "my own sin" and fear "the
    # priests" and "the Bishop" (ferncrossholt, 2026-09-29) — the same
    # default the dialogue prompt met before faith_moral_block gave a soul
    # the words for her own holy things.
    if interior and card.get("faith_code"):
        lines.append(card["faith_code"])
    if interior and card.get("secret_faith"):
        lines.append(f"  * Secret Faith (hidden from all): {card['secret_faith']}")
    if card.get("visible_traits"):
        lines.append(f"  * Nature, as all can see it: {'; '.join(card['visible_traits'])}")
    if interior:
        if card.get("hidden_traits"):
            lines.append(f"  * Nature, as only they know it: {'; '.join(card['hidden_traits'])}")
        if card.get("values"):
            lines.append(f"  * What they hold in highest regard: {', '.join(card['values'])}")
        if card.get("goals"):
            lines.append(f"  * What they want: {'; '.join(card['goals'])}")
        if card.get("secret") and card["secret"] != "None":
            lines.append(f"  * What they hide from everyone: {card['secret']}")
        if card.get("wound"):
            lines.append(f"  * The old hurt they carry: {card['wound']}")
        if card.get("voice"):
            lines.append(f"  * Their voice, how they speak: {card['voice']}")
        if card.get("public_face"):
            lines.append(f"  * The face they show: {card['public_face']}")
        if card.get("private_face"):
            lines.append(f"  * Underneath it: {card['private_face']}")
        if card.get("their_dead"):
            lines.append(f"  * Their dead, and how they hold them: {'; '.join(card['their_dead'])}")
    else:
        if card.get("shared_secrets"):
            lines.append(f"  * What the two of them hide together: {' '.join(card['shared_secrets'])}")
        # A KNOWER is not an accomplice (user, 2026-10-22): a rival rolled to
        # know the lord's affair with his sister was handed it as a secret
        # the two of them kept together.
        if card.get("known_secrets"):
            lines.append(f"  * What they hide, which the other one knows of them: {' '.join(card['known_secrets'])}")
    if not interior and card.get("public_face"):
        lines.append(f"  * How they carry themselves before others: {card['public_face']}")
    if card.get("likes"):
        lines.append(f"  * Small things that please them: {'; '.join(card['likes'])}")
    if card.get("dislikes"):
        lines.append(f"  * Small things that vex them: {'; '.join(card['dislikes'])}")
    if card.get("appearance"):
        lines.append(f"  * Appearance: {card['appearance']}")
    if card.get("clothing"):
        lines.append(f"  * Attire: {card['clothing']}")
    return "\n".join(lines)


def get_thin_kin_and_peers(conn, cid: str, exclude_ids: Optional[set] = None,
                           game_year: int = 1066, viewer_id: Optional[str] = None) -> List[str]:
    """The kin of `cid` that `viewer_id` could name — role and standing only.

    UNDER THE FOG: a living kinsman is listed only if the viewer HAS_MET
    them (meeting a girl at the market does not hand you her family tree —
    player_api's dossier rule, applied here because these names go into the
    viewer's own memory). The dead are public: a parent's death and its year
    is the kind of thing a household knows. Traits are NOT listed — another
    soul's nature is theirs to show, not the material's to tell.
    """
    from db import familiarity as fam
    exclude = set(exclude_ids or [])
    exclude.add(cid)

    my_dob_row = conn.execute("MATCH (c:Character {id: $cid}) RETURN c.dob", {"cid": cid})
    my_dob = my_dob_row.get_next()[0] if my_dob_row.has_next() else None

    out = []
    cols = ("RETURN DISTINCT x.id, x.name, x.roles, coalesce(x.is_dead, false), "
            "x.died_on, x.death_cause, x.dob ORDER BY x.dob, x.id")
    kin_queries = [
        ("Spouse", f"MATCH (c:Character {{id: $cid}})-[:MARRIED_TO]-(x:Character) {cols}"),
        ("Child", f"MATCH (c:Character {{id: $cid}})-[:IS_PARENT_OF]->(x:Character) {cols}"),
        ("Mother", f"MATCH (c:Character {{id: $cid}})-[:IS_CHILD_OF]->(x:Character) WHERE x.gender = 'Female' {cols}"),
        ("Father", f"MATCH (c:Character {{id: $cid}})-[:IS_CHILD_OF]->(x:Character) WHERE x.gender = 'Male' {cols}"),
        ("Sibling", f"MATCH (c:Character {{id: $cid}})-[:IS_CHILD_OF]->(p:Character)<-[:IS_CHILD_OF]-(x:Character) WHERE x.id <> $cid {cols}"),
        # A widow's late husband is on WIDOW_OF, never MARRIED_TO (death_engine
        # moves the edge) — and the dead are public, so he always lists.
        ("Late spouse", f"MATCH (c:Character {{id: $cid}})-[:WIDOW_OF]-(x:Character) {cols}"),
    ]
    seen_ids = set()
    from db.masked_presence import station_role
    for label, q in kin_queries:
        try:
            res = conn.execute(q, {"cid": cid})
        except Exception:
            continue  # WIDOW_OF is a lazy table; a gen child may not have it
        while res.has_next():
            kid, kname, kroles, is_dead, died_on, death_cause, kdob = res.get_next()
            if kid in exclude or kid in seen_ids or not kname:
                continue
            seen_ids.add(kid)
            eff_label = label
            if label == "Sibling" and my_dob and kdob and my_dob == kdob:
                eff_label = "Twin Sibling"
            if is_dead:
                death_year = died_on.year if died_on else None
                cause_str = f" of {death_cause}" if death_cause else ""
                when = f" in {death_year}" if death_year else ", years past"
                out.append(f"- {kname} ({eff_label}, dead{cause_str}{when})")
            else:
                if viewer_id and not fam.has_met(conn, viewer_id, kid):
                    continue
                role_desc = station_role(kroles, fallback="of the household",
                                         conn=conn, cid=kid)
                age = _age_on(kdob, datetime.date(game_year, 1, 1))
                # "living, aged N" is not decoration: given a bare child's
                # name the model buried him in 1064 (earth-11, 2026-09-04).
                aged = f", living, aged {age}" if age is not None else ", living"
                out.append(f"- {kname} ({eff_label}, {role_desc}{aged})")
            if len(out) >= 8:
                break
        if len(out) >= 8:
            break
    return out


def _age_on(dob, on: datetime.date) -> Optional[int]:
    if not dob:
        return None
    if isinstance(dob, datetime.datetime):
        dob = dob.date()
    return on.year - dob.year - ((on.month, on.day) < (dob.month, dob.day))


_PLACE_TYPES = ("County", "Settlement", "Village", "Fortification", "Structure", "Room")


def get_local_locations(conn, cid: str) -> List[str]:
    """The NAMED ground this soul's history may stand on: their roof, what
    contains it up to the settlement, and a few named structures within that
    settlement. Walks CONTAINS one hop at a time (kuzu's `*0..` is unreliable
    here) and keeps only PLACE types — memory_gen's `_places_of` was tried
    first and handed a count's wife a Chest and a Candle Stand to reminisce
    over, because a solar's children are its furnishings. The first cut of
    this scanned the whole map with a bare LIMIT 6."""
    out: List[str] = []

    def _add(name):
        if name and name not in out:
            out.append(name)

    res = conn.execute(
        "MATCH (c:Character {id: $cid})-[:LOCATED_IN]->(s:LocationNode) "
        "RETURN s.id, s.name, s.type ORDER BY s.id LIMIT 1", {"cid": cid})
    if not res.has_next():
        return out
    aid, aname, atype = res.get_next()
    if atype in _PLACE_TYPES:
        _add(aname)
    top_id, top_type = aid, atype
    for _ in range(4):
        par = conn.execute(
            "MATCH (p:LocationNode)-[:CONTAINS]->(l:LocationNode {id: $lid}) "
            "RETURN p.id, p.name, p.type ORDER BY p.id LIMIT 1", {"lid": top_id})
        if not par.has_next():
            break
        pid, pname, ptype = par.get_next()
        if ptype in _PLACE_TYPES:
            _add(pname)
        top_id, top_type = pid, ptype
        if ptype in ("Settlement", "County"):
            break
    # Named structures under the settlement (or fort) the soul lives in.
    sib = conn.execute(
        "MATCH (s:LocationNode {id: $sid})-[:CONTAINS]->(b:LocationNode) "
        "WHERE b.type IN ['Structure', 'Fortification', 'Village'] AND b.name IS NOT NULL "
        "RETURN b.name ORDER BY b.id LIMIT 5", {"sid": top_id})
    while sib.has_next():
        _add(sib.get_next()[0])
    return out[:7]


def _has_regard(conn, a: str, b: str) -> bool:
    """An absent edge is ABSENT, never a row of zeros: rendered, zeros read
    'indifferent to her, feels no pull toward her' of a husband the graph
    simply never scored. The player holds NO outward edges by design."""
    res = conn.execute(
        "MATCH (x:Character {id: $a})-[r:OPINION_OF]->(y:Character {id: $b}) "
        "RETURN r.score ORDER BY r.score LIMIT 1", {"a": a, "b": b})
    return res.has_next()


def _esteem_flags(conn, a: str, b: str):
    """A's esteem FLAGS toward B — (reproach, admires): envy and admiration,
    the two properties on ESTEEM_OF that familiarity.regard does not carry."""
    try:
        res = conn.execute(
            "MATCH (x:Character {id: $a})-[r:ESTEEM_OF]->(y:Character {id: $b}) "
            "RETURN r.reproach, r.admires ORDER BY r.reproach LIMIT 1",
            {"a": a, "b": b})
        if res.has_next():
            rp, ad = res.get_next()
            return bool(rp), bool(ad)
    except Exception:
        pass
    return False, False


def _regard_phrases(conn, feeler: str, target: str, feeler_poss: str,
                    target_obj: str, blood: bool) -> List[str]:
    """One directed regard as NOUN PHRASES with the neutral bands omitted
    (relationship_text.regard_nouns_third — the measured fix for scores and
    verb phrases being pasted into the prose). Blood kin lose the attraction
    axis: the incest penalty on that track is a slander to name."""
    from db import familiarity as fam
    from relationship_text import regard_nouns_third
    if not _has_regard(conn, feeler, target):
        return []
    raw = fam.regard(conn, feeler, target)
    rp, ad = _esteem_flags(conn, feeler, target)
    nouns = regard_nouns_third(raw, feeler_poss, target_obj,
                               reproach=rp, admires=ad)
    if blood:
        nouns.pop("attraction", None)
    return [v for v in nouns.values() if v]


def _birth_year(card) -> Optional[int]:
    try:
        return int(str(card.get("dob"))[:4])
    except (TypeError, ValueError):
        return None


def _began_txt(verb: str, year, x: Dict[str, Any], y: Dict[str, Any]) -> str:
    """", wed in 1060, when X was 19 and Y was 17" — the year AND both ages,
    counted for the model, which cannot subtract a birth year reliably."""
    try:
        year = int(year)
    except (TypeError, ValueError):
        return ""
    bx, by = _birth_year(x), _birth_year(y)
    ages = (f", when {x['name']} was {year - bx} and {y['name']} was {year - by}"
            if bx is not None and by is not None else "")
    lead = verb if verb.startswith(",") else f", {verb}"
    return f"{lead} {year}{ages}"


def _wed_year(conn, a_id: str, b_id: str) -> Optional[int]:
    """The dealt wedding year (`MARRIED_TO.wed`, life_facts), or None."""
    try:
        r = conn.execute("MATCH (a:Character {id: $a})-[r:MARRIED_TO]-(b:Character {id: $b}) "
                         "WHERE r.wed IS NOT NULL RETURN r.wed ORDER BY r.wed LIMIT 1",
                         {"a": a_id, "b": b_id})
        return r.get_next()[0].year if r.has_next() else None
    except Exception:
        return None   # a world with no `wed` column yet


def _romance_first(x, y, this_year) -> Optional[int]:
    """The first year BOTH had reached the adult line — no romance before it."""
    bx, by = _birth_year(x), _birth_year(y)
    if bx is None or by is None:
        return None
    first = max(bx, by) + __import__("db.ages", fromlist=["ROMANCE_MIN"]).ROMANCE_MIN
    return first if first <= this_year else None


def _dealt_lover_since(x, y, a_id, b_id, this_year) -> Optional[int]:
    """A lover's start year when nothing dealt one: one to six years back, the
    same for both tellings, never before both were adults."""
    floor = _romance_first(x, y, this_year)
    if floor is None:
        return None
    lo, hi = sorted((a_id, b_id))
    since = this_year - random.Random(f"loversince:{lo}:{hi}").randint(1, 6)
    return max(since, floor)


def _parent_line(parent: Dict[str, Any], child: Dict[str, Any]) -> str:
    p_label = "mother" if parent['gender'] == 'Female' else "father"
    c_label = "daughter" if child['gender'] == 'Female' else "son"
    poss = "her" if p_label == "mother" else "his"
    return f"{parent['name']} is the {p_label} of {child['name']}; {child['name']} is {poss} {c_label}"


def get_relationship_dynamics(conn, a_id: str, b_id: str, a_card: Dict[str, Any], b_card: Dict[str, Any],
                              game_date: Optional[datetime.date] = None) -> Dict[str, Any]:
    """The tie between A and B as a sentence, plus each side's regard for the
    other as noun phrases (empty when the graph never scored it)."""
    ties = []
    is_spouse = is_lover = is_rival = is_friend = is_kin = False

    def _exists(q):
        return conn.execute(q, {"a": a_id, "b": b_id}).has_next()

    if _exists("MATCH (a:Character {id: $a})-[:IS_CHILD_OF]->(b:Character {id: $b}) RETURN 1"):
        ties.append(_parent_line(b_card, a_card))
        is_kin = True
    if _exists("MATCH (a:Character {id: $a})-[:IS_PARENT_OF]->(b:Character {id: $b}) RETURN 1"):
        ties.append(_parent_line(a_card, b_card))
        is_kin = True
    if _exists("MATCH (a:Character {id: $a})-[:IS_CHILD_OF]->(p:Character)<-[:IS_CHILD_OF]-(b:Character {id: $b}) "
               "WHERE a.id <> b.id RETURN 1"):
        is_twin = bool(a_card.get("dob") and b_card.get("dob") and a_card["dob"] == b_card["dob"])
        word = "twins, born of the same mother on the same day" if is_twin else "siblings, born of the same parents"
        ties.append(f"{a_card['name']} and {b_card['name']} are {word}")
        is_kin = True
    this_year = (game_date or datetime.date(1066, 1, 1)).year
    if _exists("MATCH (a:Character {id: $a})-[:MARRIED_TO]-(b:Character {id: $b}) RETURN 1"):
        h, w = (a_card, b_card) if a_card['gender'] == 'Male' else (b_card, a_card)
        # THE WEDDING YEAR, STATED (2026-09-30). life_facts deals `wed` no
        # earlier than both sixteenth birthdays, but this line used to say only
        # "husband and wife" — so the model placed the wedding anywhere in the
        # window, which opens at six, and a playtest read "married at 13".
        ties.append(f"{h['name']} and {w['name']} are husband and wife"
                    f"{_began_txt('wed in', _wed_year(conn, a_id, b_id), h, w)}")
        is_spouse = True
    if _exists("MATCH (a:Character {id: $a})-[:IS_LOVER]-(b:Character {id: $b}) RETURN 1"):
        # ONE `since` FOR THREE WRITERS. The dice deal the year the affair
        # began (population_engine.assign_secret_partners) and it rides the
        # secret_store entry; the secret text and the long memory were written
        # to it, so the shared history is told the same year rather than
        # inventing its own.
        # A lover with no secret entry (the forge's lovers, the servant lover)
        # has no dealt year; one is dealt here, never before both were sixteen,
        # rather than leaving the model to date it ("when we were 14 and 16").
        since = _shared_secret_since(a_card.get("secret_entries"), b_id) \
            or _shared_secret_since(b_card.get("secret_entries"), a_id) \
            or _dealt_lover_since(a_card, b_card, a_id, b_id, this_year)
        ties.append(f"{a_card['name']} and {b_card['name']} are lovers"
                    f"{_began_txt(', and have been since', since, a_card, b_card)}, "
                    f"and it is a thing the court is not meant to know")
        is_lover = True
    if _exists("MATCH (a:Character {id: $a})-[:IS_RIVAL]-(b:Character {id: $b}) RETURN 1"):
        ties.append(f"{a_card['name']} and {b_card['name']} are rivals, and the ground of it is "
                    f"{_rivalry_ground(a_id, b_id, conn)}; each stands in the way of what the other wants, "
                    f"and neither has forgiven it")
        is_rival = True
    if _exists("MATCH (a:Character {id: $a})-[:IS_FRIEND]-(b:Character {id: $b}) RETURN 1"):
        ties.append(f"{a_card['name']} and {b_card['name']} count each other friends")
        is_friend = True
    # WERE LOVERS ONCE (drama arcs, Stage C): a courtship that ended, or a night
    # shared, between the pair. Those deeds fall only in years when neither was
    # wed (the adultery law), so this is never a secret. It is a tie like
    # IS_LOVER for the telling: reciprocated, and the lens may be romantic.
    was_lover = False
    try:
        from db import deeds as _deeds
        rows = conn.execute(
            "MATCH (a:Character {id: $a})-[:INVOLVED_IN]->(d:Deed)<-[:INVOLVED_IN]-"
            "(b:Character {id: $b}) WHERE d.kind IN ['courtship_ended', 'one_night'] "
            "RETURN d.kind, d.minute, d.id ORDER BY d.minute, d.id", {"a": a_id, "b": b_id})
        while rows.has_next():
            kind, minute, _did = rows.get_next()
            when = _deeds.date_of_abs_or_none(minute)
            yr = f" in {when.year}" if when else ""
            if kind == "courtship_ended":
                ties.append(f"{a_card['name']} and {b_card['name']} were lovers once; "
                            f"it ended{yr}")
            else:
                ties.append(f"{a_card['name']} and {b_card['name']} once shared a bed{yr}")
            was_lover = True
    except Exception:
        pass
    # A PAST AFFAIR FROM THE SECRET PAST (drama arcs Stage S, Argon finding
    # 6b): an `intimacy` deed between the two that has ENDED (ongoing false —
    # an ended affair, a single night, the night a bastard was got). It is a
    # secret deed, so the line is the pair's own knowledge: told only where
    # BOTH of the pair are its doers (actor/partner), which a pair prompt's
    # two rememberers always are when it is theirs. A pair who are lovers
    # still keep the line above and no "once" beside it. One line per pair:
    # the longest of them (an affair outranks the night got of it).
    if not is_lover:
        try:
            from db import deeds as _deeds_p
            rows = conn.execute(
                "MATCH (a:Character {id: $a})-[ra:INVOLVED_IN]->(d:Deed)<-[rb:INVOLVED_IN]-"
                "(b:Character {id: $b}) WHERE d.kind = 'intimacy' "
                "AND coalesce(d.ongoing, true) = false "
                "AND ra.role IN ['actor', 'partner'] AND rb.role IN ['actor', 'partner'] "
                "RETURN d.minute, coalesce(d.end_minute, 0), d.id ORDER BY d.minute, d.id",
                {"a": a_id, "b": b_id})
            best = None
            while rows.has_next():
                minute, end_minute, did = rows.get_next()
                minute = int(minute or 0)
                span = max(0, int(end_minute or 0) - minute)
                key = (span, int(end_minute or 0), str(did))
                if best is None or key > best[0]:
                    best = (key, minute, int(end_minute or 0))
            if best is not None:
                _k, minute, end_minute = best
                if end_minute - minute > 2 * 1440:
                    when = _deeds_p.date_of_abs_or_none(end_minute)
                    yr = f" in {when.year}" if when else ""
                    ties.append(f"{a_card['name']} and {b_card['name']} were lovers once, "
                                f"in secret; it ended{yr}")
                else:
                    when = _deeds_p.date_of_abs_or_none(minute)
                    yr = f" in {when.year}" if when else ""
                    ties.append(f"{a_card['name']} and {b_card['name']} once shared a bed "
                                f"in secret{yr}")
                was_lover = True
        except Exception:
            pass
    # Children the two have together — stated outright, with age and life,
    # so neither telling invents a death or a birth.
    kids = conn.execute(
        "MATCH (a:Character {id: $a})-[:IS_PARENT_OF]->(k:Character)<-[:IS_PARENT_OF]-(b:Character {id: $b}) "
        "RETURN DISTINCT k.name, k.gender, k.dob, coalesce(k.is_dead, false), k.died_on ORDER BY k.dob, k.name",
        {"a": a_id, "b": b_id})
    kid_lines = []
    while kids.has_next():
        kname, kgender, kdob, kdead, kdied = kids.get_next()
        word = "daughter" if kgender == "Female" else "son"
        if kdead:
            kid_lines.append(f"a {word}, {kname}, dead" + (f" in {kdied.year}" if kdied else ""))
        else:
            age = _age_on(kdob, game_date or datetime.date(1066, 1, 1))
            kid_lines.append(f"a living {word}, {kname}" + (f", aged {age}" if age is not None else ""))
    if kid_lines:
        ties.append(f"between them they have {'; '.join(kid_lines)}")
    elif is_spouse or is_lover:
        # THE ABSENCE, STATED (10-18 bug inbox). Silence here read as licence:
        # the licence names births among the things such a life holds, and a
        # childless wife's memory said "in 1060 she bore my son" with no son in
        # the tree. A child the graph does not hold must not be told.
        ties.append(f"{a_card['name']} and {b_card['name']} have no child together: "
                    f"no child, living or dead, has ever been born to them")

    if "Player" in a_card.get("roles", []):
        if _exists("MATCH (c:Character {id: $b}) WHERE c.council_of = $a RETURN 1"):
            ties.append(f"{b_card['name']} sits on {a_card['name']}'s sworn council as {b_card['station_role']}")
    # THE TIE'S SHAPE FOR THE WARMTH DEAL (recollection warmth). Read-only and
    # each fenced: CONCUBINE_OF is a lazy table, `serves_cid` a lazy column, and
    # page_of() would auto-heal (write), so the page test reads the column.
    def _flag(q):
        try:
            return _exists(q)
        except Exception:
            return False
    is_concubine = (_flag("MATCH (a:Character {id: $a})-[:CONCUBINE_OF]->(b:Character {id: $b}) RETURN 1")
                    or _flag("MATCH (b:Character {id: $b})-[:CONCUBINE_OF]->(a:Character {id: $a}) RETURN 1"))
    is_council = (_flag("MATCH (c:Character {id: $b}) WHERE c.council_of = $a RETURN 1")
                  or _flag("MATCH (c:Character {id: $a}) WHERE c.council_of = $b RETURN 1"))
    _not_courtier = "NOT ('Lady-in-waiting' IN c.roles OR 'Companion' IN c.roles OR 'Squire' IN c.roles)"
    is_page = (_flag(f"MATCH (c:Character {{id: $b}}) WHERE c.serves_cid = $a AND {_not_courtier} RETURN 1")
               or _flag(f"MATCH (c:Character {{id: $a}}) WHERE c.serves_cid = $b AND {_not_courtier} RETURN 1"))
    is_household = (_flag("MATCH (c:Character {id: $b}) WHERE c.serves_cid = $a RETURN 1")
                    or _flag("MATCH (c:Character {id: $a}) WHERE c.serves_cid = $b RETURN 1"))
    if not ties:
        ties.append(f"{a_card['name']} and {b_card['name']} are of the same court and have known each other for years")

    blood = is_kin and not is_lover
    return {
        "status": "; ".join(ties),
        "is_spouse": is_spouse,
        "is_lover": is_lover,
        "was_lover": was_lover,
        "is_rival": is_rival,
        "is_friend": is_friend,
        "is_kin": is_kin,
        "is_concubine": is_concubine,
        "is_council": is_council,
        "is_page": is_page,
        "is_household": is_household,
        "romance_first": _romance_first(a_card, b_card, this_year) if (is_spouse or is_lover) else None,
        "regard_a_to_b": _regard_phrases(conn, a_id, b_id, a_card['pronoun_possessive'], b_card['pronoun_object'], blood),
        "regard_b_to_a": _regard_phrases(conn, b_id, a_id, b_card['pronoun_possessive'], a_card['pronoun_object'], blood),
    }


# ==============================================================================
# THE TWO CALLS
#
# One call that sees both souls whole writes both memories knowing both
# secrets, and the prose instruction telling it not to leak is exactly the
# kind of ban AGENTS.md says fails on this model class (it did: 2 of 5 pairs in
# the 2026-09-04 review). So the pair is written in TWO calls. The first sees
# the rememberer whole and the other from the outside, and writes the
# chronicler's account plus the first side. The second sees the second soul
# whole, the first from the outside, and the chronicler's account as what
# happened — so both tellings stand on the same events and neither can carry
# what its teller could not know. Player-first ordering keeps the player's
# card a shared prefix for the llama KV cache across the first calls.
# ==============================================================================

STAGE1_SYSTEM = (
    "You write what one person in England in the year 1066 holds in memory of another person they have known for years.\n\n"
    "You are given the rememberer whole, inside and out, and the other person only as the rememberer can see them from the outside: "
    "face, dress, station, bearing, kin, and how the two stand to each other. What the rememberer believes of the other's inner life "
    "they have gathered from what was seen and heard over the years.\n\n"
    "THE WARMTH. The material names how the rememberer holds the other, and it sets the temperature of every sentence: a fond telling "
    "is fond, small exasperations and all; an easy one is easy; a cold one is cold. It is the warmth proper to what the two are "
    "to each other as HOW THE TWO STAND gives it, a parent's, a sibling's, a liege's, a friend's. Where the material carries an "
    "attraction, the pull may be felt and left unspoken; anything that passed between them as lovers, a courting, a kiss, a bed, "
    "happened only where the material names them lovers, spouses or concubine, now or before.\n\n"
    "THE LENS. Where the material names THE LENS, that one part of the rememberer's nature colours this reading. The rest of their "
    "nature is who they are, and stays in the background of this telling.\n\n"
    "THE VOICE. Write in the rememberer's first person, in their own voice where their card gives it, and the concrete speech of their station, "
    "as they would tell it to one person who was not there and has asked what the other is to them.\n\n"
    "THE SHAPE. The material deals THE SHAPE of this telling and THE LENGTH of it in sentences; follow both. The shape decides where "
    "the telling begins and how its days are laid out.\n\n"
    "THE DAY. The telling is THE DAY the material names, told whole: where they were, what was said and done, what each of them "
    "wanted, what came of it, and what it showed the rememberer of the other. At most one other day stands beside it, and only where "
    "THE SHAPE asks for two. The other's nature, habits and the particular the rememberer's eye comes back to are shown inside that "
    "day, in what they did and said, never listed beside it. A day carries its year from THE YEARS given below, which are counted for "
    "you and are binding; where the rememberer cannot know the other's reason, they give the one they believe.\n\n"
    "THEIR DEAD. A death among the rememberer's own is felt as their card says they hold the dead: grief for one they loved, and "
    "whatever else the bond leaves behind for one they did not. The telling names that feeling in the plain word for it, as their "
    "nature lets it show.\n\n"
    "Kinship given in the material fixes who bore whom, who raised whom, and whose child any dead child was; keep every birth and "
    "death with the parent it belongs to. The material names one particular the rememberer's eye comes back to in the other; it "
    "appears once, as a thing seen on one of those days. Where the material lists what the rememberer already holds in memory of the "
    "other, those things happened in the years given: the history stands on them, agrees with their years, and does not tell them a "
    "second time. Where the two are rivals, the material names the ground of it: THE DAY, or the one other day, is the day that "
    "ground was contested, and the verdict carries the grievance. Only the people and places named in the material exist.\n\n"
    "Return one JSON object with exactly these keys:\n"
    "{\n"
    '  "relationship_tone": two or three words for how the rememberer holds the other, agreeing with THE WARMTH,\n'
    '  "defining_moments": a list of one or two short titles, each naming a day between them and its year,\n'
    '  "shared_history": two or three sentences both of them would agree happened, telling what passed between the two '
    'on that day and why it fell out as it did,\n'
    '  "perspective": the rememberer\'s telling of that history in their first person and voice, '
    'in THE SHAPE and at THE LENGTH the material gives,\n'
    '  "verdict": as many sentences as the material gives for it, what the rememberer would say to a friend about where things stand with the other now, built on '
    'THE TURN the material names, and as warm or as cold as THE WARMTH,\n'
    '  "the_day": THE DAY as the history tells it, an object {"year": the year it fell in, "who_acted": the full name of whichever '
    'of the two did the thing, "what": a few words for the thing done, without the doer\'s name}\n'
    "}"
)

STAGE2_SYSTEM = (
    "You write what one person in England in the year 1066 holds in memory of another they have known for years, when the other has "
    "already told their side.\n\n"
    "You are given the settled account of what passed between the two and the titles of its turning points. That account is what "
    "happened; this person's telling must stand on the same events and the same years. You are given this person whole, inside and out, "
    "and the other only as this person can see them from the outside: face, dress, station, bearing, kin, and how the two stand to each "
    "other. What this person believes of the other's inner life they have gathered from what was seen and heard. They lived the same "
    "years and may have understood them differently, through their own station, nature and hurts.\n\n"
    "THE WARMTH. The material names how this person holds the other, and it sets the temperature of every sentence: a fond telling is "
    "fond, small exasperations and all; an easy one is easy; a cold one is cold. It is the warmth proper to what the two are to each "
    "other as HOW THE TWO STAND gives it. Where the material carries an attraction, the pull may be felt and left unspoken; anything "
    "that passed between them as lovers, a courting, a kiss, a bed, happened only where the material names them lovers, spouses or "
    "concubine, now or before.\n\n"
    "THE LENS. Where the material names THE LENS, that one part of this person's nature colours this reading; the rest of their "
    "nature stays in the background.\n\n"
    "THE VOICE. Write in this person's first person, in their own voice where their card gives it, and the concrete speech of their "
    "station, as they would tell it to one person who was not there and has asked what the other is to them.\n\n"
    "THE SHAPE. The material deals THE SHAPE of this telling and THE LENGTH of it in sentences; follow both. The material names THE "
    "DAY this person's telling turns on, among the same years, and THE TURN their verdict is built on. Kinship given in the material fixes who bore whom, who raised whom, and whose child any dead child was. "
    "THE YEARS given below are counted for you and are binding.\n\n"
    "THE REASONS. They did what they did for a reason of their own, and they credit the other with reasons too. Where the other's "
    "telling gave a cause, this person may have read the same act differently: say what THEY believed was wanted, and what came of it.\n\n"
    "THEIR DEAD. A death among this person's own is felt as their card says they hold the dead, and the telling names that feeling in "
    "the plain word for it, as their nature lets it show.\n\n"
    "The material names one particular this person's eye comes back to in the other; it appears once, as a thing seen on one of those "
    "days. Where the material lists what this person already holds in memory of the other, those things happened in the years given: "
    "the telling stands on them, agrees with their years, and does not tell them a second time. Where the two are rivals, the material "
    "names the ground of it: this person's telling keeps that grievance alive, from their own side of it, and the verdict carries it. "
    "Only the people and places named in the material exist.\n\n"
    "Return one JSON object with exactly these keys:\n"
    "{\n"
    '  "perspective": this person\'s telling of the same history in their first person and voice, in THE SHAPE and at THE LENGTH the material gives,\n'
    '  "verdict": as many sentences as the material gives for it, what they would say to a friend about where things stand with the other now, built on THE TURN '
    'the material names, and as warm or as cold as THE WARMTH\n'
    "}"
)

# THE ADULT LICENCE. Edge memories were the one prose lane the forge's shared
# style blocks never reached — this module imports gen_style for `deal_distinct`
# and nothing else — so neither MATURE_CONTENT nor AI_TELL_RULES has ever
# governed it. Measured on earth-13 (2026-09-06): a pair thirteen years into an
# affair "moved from mere glances to the hayloft" and were "bound by the
# dampness of the hay", never once said to have lain together.
#
# Written in the AFFIRMATIVE on purpose. The ban-shaped wording this project
# used elsewhere ("do NOT censor, soften, euphemise") primes the very words it
# forbids — the same lesson commit 57803b0 paid for when negative bans made the
# model parrot the banned phrase. Say what the prose SHOULD do.
#
# It pins 1066 register in the same breath as it lifts the brake: released
# alone, the licence pulls this model toward a modern uncensored-fiction voice,
# which is a different wrong answer from the coy one.
_ADULT_LICENCE = (
    "THESE TWO ARE GROWN, AND THIS IS ADULT HISTORICAL FICTION. Write the years between them the "
    "way a novelist writes them, naming the deed and what it cost. Where the material gives them a "
    "bed, a blow, a betrayal, a birth or a killing, the telling says what was done, who did it and "
    "in what year, in the concrete words a person of 1066 would use for it. These belong in such a "
    "life and are named outright when the material carries them: bedding, and what bodies do "
    "together; a woman got with child; a birth, and what a birth costs; blows, beatings, maiming, "
    "killing; the rope and the law's cruelty; drink, the pox, a wound gone bad; betrayal, theft "
    "and debt. Give them the same directness you would give a harvest or a journey.\n\n"
)

# THE STYLE GOVERNOR, and the measured reason this lane is the purplest in the
# game. Every other prose lane gets AI_TELL_RULES; this one never has, so the
# model reaches for a simile in place of the fact. Measured on earth-13
# (2026-09-06): the licence BELOW, added alone, pushed simile and abstraction UP
# (26 -> 46 tells over 18 tellings) because permission without a style rule buys
# richer evasion, not plainer speech.
#
# Deliberately NOT AI_TELL_RULES itself: that block spells out the phrases it
# forbids ('a wolf', 'a symphony of'), and this project has already paid for
# that shape once — commit 57803b0 found negative bans made the model parrot the
# banned words. This says the same thing in the affirmative and names nothing it
# does not want back.
_PLAIN_TELLING = (
    "TELL IT STRAIGHT. Every sentence carries something a person standing there could have seen, "
    "heard or counted: a hand, an object, a room, a sum, a word actually said. Where a comparison "
    "offers itself, put the thing itself in its place: the act, the object, the year. A person is shown "
    "by a thing they did or said, on its day. A feeling, when it is felt, is named in the plain word for it. "
    "Name what was done in the word the people of that house would have used for it, and let that word stand.\n\n"
)

# Both openings are the anchor the two blocks are spliced behind, so they land
# second and third — the model weighs the head of a prompt hardest, and the
# parley prompt's own licence has spent its life buried at rule 12.
_S1_OPEN = ("You write what one person in England in the year 1066 holds in memory of another "
            "person they have known for years.\n\n")
_S2_OPEN = ("You write what one person in England in the year 1066 holds in memory of another they "
            "have known for years, when the other has already told their side.\n\n")

_S1_BASE = STAGE1_SYSTEM
_S2_BASE = STAGE2_SYSTEM

# The style governor rides on EVERY pair; the licence only on grown ones.
STAGE1_SYSTEM = _S1_BASE.replace(_S1_OPEN, _S1_OPEN + _PLAIN_TELLING, 1)
STAGE2_SYSTEM = _S2_BASE.replace(_S2_OPEN, _S2_OPEN + _PLAIN_TELLING, 1)
STAGE1_SYSTEM_ADULT = _S1_BASE.replace(_S1_OPEN, _S1_OPEN + _PLAIN_TELLING + _ADULT_LICENCE, 1)
STAGE2_SYSTEM_ADULT = _S2_BASE.replace(_S2_OPEN, _S2_OPEN + _PLAIN_TELLING + _ADULT_LICENCE, 1)

# A silent no-op here would ship the coy prompt under the adult name, which is
# exactly the failure this block exists to end. Fail loudly if an opening drifts.
if STAGE1_SYSTEM_ADULT == STAGE1_SYSTEM or STAGE2_SYSTEM_ADULT == STAGE2_SYSTEM:
    raise RuntimeError("edge_memory_engine: the adult-licence anchor no longer "
                       "matches its stage prompt opening")

_ADULT_AGE = __import__("db.ages", fromlist=["ROMANCE_MIN"]).ROMANCE_MIN

# Kept for the harness and any reader that still asks for it by the old name.
SYSTEM_PROMPT = STAGE1_SYSTEM


def _shared_secret_texts(entries: List[Dict[str, Any]], viewer_id: str) -> List[str]:
    """The secrets of one soul that `viewer_id` is PARTY to — a two-way secret
    whose other party is the viewer."""
    return [e["text"] for e in entries or []
            if e.get("text") and e.get("with") == viewer_id]


def _known_secret_texts(entries: List[Dict[str, Any]], viewer_id: str) -> List[str]:
    """The secrets of one soul that `viewer_id` KNOWS without being party to
    them (a rolled or told knower). Both lists reach the card above the
    pair's history, so the leak guard counts their words as given."""
    return [e["text"] for e in entries or []
            if e.get("text") and e.get("with") != viewer_id
            and viewer_id in (e.get("known_to") or [])]


def _exterior_view(card: Dict[str, Any], viewer_id: str) -> Dict[str, Any]:
    view = dict(card)
    view["shared_secrets"] = _shared_secret_texts(card.get("secret_entries") or [], viewer_id)
    view["known_secrets"] = _known_secret_texts(card.get("secret_entries") or [], viewer_id)
    return view


# WHAT THE EYE COMES BACK TO. Fourteen souls looking at one count all wrote
# "a good man, too soft for the world" (7 of 14 verdicts, earth-11,
# 2026-09-04): his two traits are the only handle every telling was given.
# So each rememberer is DEALT one observable about the other that their
# telling turns on — a slot kind, not a line, per the memory-prose law (a
# shared word list makes every memory read the same; a dealt particular
# pulls a different scene out of each).
_OBSERVABLES = {
    "hands": "a time their hands did something the rememberer still sees",
    "table": "a meal where they took, gave or left something",
    "servants": "a word they gave a servant or one of the small folk",
    "prayer": "a rite or a vigil of their faith, and what they did at it",
    "coin": "a sum they paid, kept back or gave away",
    "anger": "the one time their temper was seen in full",
    "laugh": "a time they laughed until they could not stop",
    "silence": "a question they would not answer, or answered late",
    "walk": "a day they came into a room, or left it",
    "dress": "a garment they gave, wore, mended or would not wear",
    "children": "a child or a beast they were kind to",
    "cups": "a night of drink, and what was said in it",
    "promises": "a promise made in the rememberer's hearing, and what became of it",
    "sickness": "a sickbed, theirs or another's, and who sat by it",
    "weather": "a bad winter, a flood or a hard road they came through",
    "gifts": "a gift passed between the two, and what it was taken to mean",
    "song": "a song or a tale they told, and who was listening",
    "courage": "a time they stood up when it was easier not to",
    "craft": "a thing they made or mended with their own hands",
    "tears": "a time they wept, or would not",
}


# The one adult line, spelled for the prompt (db.ages.ADULT_AGE is the number).
_ADULT_AGE_WORD = {16: "sixteenth", 15: "fifteenth", 14: "fourteenth", 18: "eighteenth"}.get(
    __import__("db.ages", fromlist=["ROMANCE_MIN"]).ROMANCE_MIN, "sixteenth")


# THE GROUND OF A RIVALRY. Told only "are rivals", the model wrote two
# tellings that bordered on fond (earth-13, 2026-09-05: the count and his
# captain, "a restless thing, watching her"): a rivalry with no cause is a
# word, and the prose drifts to whatever the regard phrases carry. So each
# rival pair is dealt the thing they contend for -- a noun phrase, per the
# memory-prose law, never a line -- and the history is told to turn on it.
_RIVALRY_GROUNDS = {
    "office": "an office one holds and the other wanted",
    "favour": "the lord's ear, and who has it",
    "land": "a strip of land, a right of way, or a mill both claim",
    "match": "a marriage one of them made and the other was refused",
    "slight": "a slight at table that was never answered",
    "judgement": "a judgement given against one of them at the other's word",
    "coin": "a debt, a price, or a purse one thinks the other took",
    "kin": "a wrong done to one's kin by the other's",
    "arms": "a fight, a wound, or a horse, and who was in the right",
    "faith": "how the faith should be kept, and who is lax in it",
    "servant": "a servant one took from the other's household",
    "word": "a promise one says the other broke",
    # The unmaterial half (the user, 2026-09-05: "too much of debts and grain
    # stores"): most dislike has no ledger behind it.
    "years": "years of small provocations, and nothing either could name",
    "hall": "a thing said before the whole hall that could not be unsaid",
    "jest": "a jest that cut, and the laughter that followed it",
    "manner": "a manner that grates, and always has",
    "boast": "a boast nobody believed, and the one who said so",
    "courtesy": "a courtesy withheld in front of the court",
    "feast": "the same argument at every feast, never settled",
    "precedence": "who sits nearer the lord, and who was moved down",
}


# THE SHAPE OF A TELLING. Every pair used to share one form: four to six
# sentences, a turning point with its year, a guess at the other's reason, a
# two-sentence judgement — fourteen slides read as one template filled
# fourteen times (user, 2026-10-20). Dealt per pair without repeats across one
# rememberer's pairs, with a dealt length. Noun phrases, per the memory-prose law.
TELLING_SHAPES = {
    "whole": "one day told whole, from its start to what came after",
    "answer": "two days years apart, the second answering the first",
    "habit": "a habit of many years, and the one day it broke",
    "first": "the first time they met, and how things stand now",
    "said": "a thing said once, and what it came to mean",
    "question": "a question the rememberer still turns over, and the day behind it",
    "object": "a thing that passed between them on that day, and what it came to mean",
    "yesterday": "the day the rememberer most often thinks of, told as if it were yesterday",
    "glad": "a day the rememberer is glad of, or ashamed of, and why",
}
PERSPECTIVE_LENGTHS = (3, 4, 4, 5, 5, 6, 7)
VERDICT_LENGTHS = (1, 2, 2, 3)

# HOW THE REMEMBERER HOLDS THE OTHER. The player holds no regard edges by
# design (_has_regard), so the player's tellings had no warmth signal at all
# and the prompt's own framing made every reading suspicious — a Shy, Content
# count called his whole council faithless (netherbyholt, 2026-10-20). Bands,
# then a phrase dealt within the band. Noun phrases only.
WARMTH_BANDS = {
    "fond": ("a deep, plain fondness", "an old, steady affection",
             "a trust that has never once been broken",
             "a fondness that has weathered a quarrel or two",
             "a gladness in the other's company"),
    "easy": ("an easy affection", "a comfortable trust built over years",
             "a liking with a few old irritations in it", "a steady goodwill",
             "the ease of long habit"),
    "mixed": ("affection with an old grievance in it", "a respect that has a sore place",
              "a loyalty that is sometimes tried",
              "a fondness and an exasperation in equal parts"),
    "cool": ("a working respect, and little more", "a wariness that has its reasons",
             "a distance neither has tried to close",
             "a politeness kept up for the household's sake"),
    "cold": ("a dislike of long standing", "an old enmity",
             "a contempt kept behind good manners"),
}

# WHERE THINGS STAND NOW: the turn of the verdict, so it says where the two
# are rather than defining the other ("She is a woman who…" in 10 of 14). The
# warm half serves fond and easy holdings, the cool half cool and cold ones;
# mixed draws from either.
VERDICT_TURNS = {
    "warm": {
        "hope": "a hope the rememberer still holds for them",
        "kindness": "a kindness the rememberer means to repay",
        "proud": "a pride in them the rememberer seldom says aloud",
        "rely": "the thing the rememberer would trust them with above anyone",
        "miss": "what the rememberer would miss if they were gone",
        "worry": "a worry for them, and what it is about",
        "thanks": "a thanks never quite said",
        "jest": "a jest between them that still holds",
    },
    "cool": {
        "debt": "a debt between them still unpaid, in coin or in kind",
        "want": "a thing the rememberer wants from them and has not asked for",
        "quarrel": "a quarrel left half-finished",
        "limit": "a trust that stops at one particular thing",
        "use": "the use the rememberer has for them, and its limit",
        "envy": "something they have that the rememberer lacks",
        "duty": "what each owes the other by station, and whether it is paid",
        "question": "a question the rememberer has never put to them",
    },
}

# A DAY OF THEIR OWN, for a pair whose shared record is spent on earlier pairs
# (the court's one hunt went to every pair at once: 6 of 14, farrowdaleshire)
# and for every third pair regardless, so not every telling is a court occasion.
DAY_KINDS = {
    "help": "a help given when it was needed",
    "mend": "a quarrel and its mending",
    "loss": "a loss borne together",
    "journey": "a journey made together",
    "joke": "a joke that has never worn out",
    "sick": "a sickness one of them nursed the other through",
    "gift": "a gift and how it was taken",
    "first": "the first meeting",
    "promise": "a promise kept",
    "lesson": "a thing one taught the other",
    "winter": "a hard winter got through",
    "feastday": "a holy day of their faith or a feast-day of their own",
    "work": "a piece of work done side by side",
    "secret": "a small secret kept between them",
}

# THE SAME, FOR A PAIR WITH NO GOODWILL IN IT. Argon (2026-10-20): a rival or a
# cold pair dealt from DAY_KINDS was told to open their enmity on nursing each
# other or a shared joke. Rivals and cool/cold holdings deal from here instead.
COLD_DAY_KINDS = {
    "word": "a word said in company that was not forgotten",
    "claim": "a claim where one stood in the other's way",
    "bargain": "a bargain that left a bad taste",
    "refused": "a gift refused, or taken badly",
    "winter": "a hard winter under one roof",
    "first": "the first meeting",
    "place": "a place at table given to the wrong one",
    "debt": "a sum lent and slow to come back",
    "witness": "a time one saw the other at their worst",
}


# ==============================================================================
# THE DEAL (recollection warmth, 2026-10-20)
#
# Everything below is dealt from stable seeds, so the forge run twice gives the
# same deal. A DEALER (`{rememberer_id: state}`, one per forge, shared by every
# pair of that run) spreads days, lenses, turns and shapes across a
# rememberer's pairs without repeats; `dealer=None` gives each call a fresh one.
# ==============================================================================

# The traits that colour a telling darkly. Every name exists in traits.json
# (Cruel and Envious, named in the plan, do not); the rememberer's HIDDEN
# traits count as dark too, whatever their name.
DARK_TRAITS = frozenset({
    "Paranoid", "Deceitful", "Wrathful", "Greedy", "Arrogant", "Callous",
    "Vengeful", "Sadistic",
})
# Never a lens: bookkeeping tokens, not a temperament.
_LENS_NEVER = frozenset({"Secret Child", "Fecund", "Sterile", "Time Traveler"})

# DESIRE IS A LENS ONLY FOR LOVERS. Dealt as the lens of a pair that is not
# lovers or spouses, a desire trait wrote a romance that does not exist: Count
# Bohemond's "Incestuous" coloured his telling of Cwenburh, a sister who is not
# his lover, into an affair (user, 2026-10-20). These colour only a pair the
# world holds as lovers, spouses or concubine.
_DESIRE_TRAITS = frozenset({"Adulterer", "Against Nature", "Deviant", "Incestuous", "Lustful"})
_PHYSICAL_TRAITS = None
_CONDITION_TRAITS = None

_BANDS = ("fond", "easy", "mixed", "cool", "cold")      # warm -> cold
_DEAD_DARK = frozenset({"Callous", "Sadistic", "Wrathful", "Vengeful"})


def _physical_traits() -> frozenset:
    """Trait names that are a body, not a temperament (traits.json 'physical')."""
    global _PHYSICAL_TRAITS
    if _PHYSICAL_TRAITS is None:
        names = set()
        try:
            with open(_TRAITS_PATH, "r", encoding="utf-8") as f:
                ph = (json.load(f).get("physical") or {})
            for grp in ph.get("mutually_exclusive_groups") or []:
                names.update(grp)
            names.update(ph.get("independent") or [])
        except Exception:
            pass
        _PHYSICAL_TRAITS = frozenset(names)
    return _PHYSICAL_TRAITS


def _condition_traits() -> frozenset:
    """Clinical names (traits.json 'hidden_personality_conditions'). A lens
    drawn from one carries the behavioural description only, never the name:
    the rememberer does not know the word for what they are."""
    global _CONDITION_TRAITS
    if _CONDITION_TRAITS is None:
        try:
            with open(_TRAITS_PATH, "r", encoding="utf-8") as f:
                _CONDITION_TRAITS = frozenset(
                    (json.load(f).get("hidden_personality_conditions") or {}))
        except Exception:
            _CONDITION_TRAITS = frozenset()
    return _CONDITION_TRAITS


def _trait_name(entry: str) -> str:
    """The bare trait name of a card entry (trait_with_desc gives 'Name (desc)')."""
    return str(entry or "").split(" (", 1)[0].strip()


def _dstate(dealer: Dict[str, Any], cid: str) -> Dict[str, Any]:
    """One rememberer's running state in the dealer. `k` counts the pairs
    already compiled for them."""
    st = dealer.get(cid)
    if st is None:
        st = dealer[cid] = {"k": 0, "days": set(), "lens": [], "turns": set(),
                            "shapes": set(), "kinds": set()}
    return st


def _opinion_band(op: int) -> str:
    """An opinion score as a band, on relationship_text's own thresholds
    (the same cuts relationship_text.regard_nouns_third words the regard by)."""
    from relationship_text import (_OPINION_DISLIKES, _OPINION_COOL,
                                   _OPINION_INDIFFERENT, _OPINION_WARM)
    if op <= _OPINION_DISLIKES:
        return "cold"
    if op <= _OPINION_COOL:
        return "cool"
    if op <= _OPINION_INDIFFERENT:
        return "mixed"
    if op <= _OPINION_WARM:
        return "easy"
    return "fond"


def _shift_band(band: str, colder: int) -> str:
    """`colder` bands toward cold (negative = warmer), clamped."""
    i = _BANDS.index(band) + int(colder)
    return _BANDS[max(0, min(len(_BANDS) - 1, i))]


def _relation_base_band(flags: Dict[str, Any], rng: random.Random) -> str:
    """The band the tie alone implies, rival FIRST (a rival stays a rival)."""
    r = rng.random()
    if flags.get("is_rival"):
        return "cool" if r < 0.70 else "cold"
    if (flags.get("is_spouse") or flags.get("is_lover") or flags.get("is_friend")
            or flags.get("is_kin")):
        return "fond" if r < 0.70 else "easy"
    if (flags.get("is_council") or flags.get("is_page") or flags.get("is_concubine")
            or flags.get("is_household")):
        return "easy" if r < 0.60 else ("fond" if r < 0.85 else "mixed")
    return ("easy", "mixed", "cool")[min(2, int(r * 3))]


def _band_phrase(band: str, seed: str) -> str:
    from db.gen_style import deal_distinct
    pool = WARMTH_BANDS.get(band) or WARMTH_BANDS["easy"]
    return deal_distinct({p: p for p in pool}, seed, 1)[0]


def warmth_band_of(conn, rem_card: Dict[str, Any], oth_card: Dict[str, Any],
                   dynamics: Dict[str, Any]) -> str:
    """How `rem` holds `oth`, as one of fond/easy/mixed/cool/cold.

    An NPC with an OPINION_OF edge: that opinion (the edge is the world's own
    word). The PLAYER holds no regard edges by design (_has_regard), so the
    player's band is the tie's base band, nudged by how the OTHER holds the
    player. An NPC the graph never scored falls back to the tie's base band."""
    from db import familiarity as fam
    rid, oid = rem_card["id"], oth_card["id"]
    rng = random.Random(f"warmbase:{rid}|{oid}")
    is_player = "Player" in (rem_card.get("roles") or [])
    band = None
    if not is_player:
        try:
            if _has_regard(conn, rid, oid):
                band = _opinion_band(int(fam.regard(conn, rid, oid).get("opinion") or 0))
                # A rival is not held fondly because one score says so.
                if dynamics.get("is_rival") and band in ("fond", "easy"):
                    band = "mixed"
        except Exception:
            band = None
    if band is None:
        band = _relation_base_band(dynamics, rng)
    if is_player:
        try:
            from relationship_text import _OPINION_DISLIKES, _OPINION_COOL, _OPINION_WARM
            reproach, _ad = _esteem_flags(conn, oid, rid)
            colder = 0
            if _has_regard(conn, oid, rid):
                op = int(fam.regard(conn, oid, rid).get("opinion") or 0)
                if dynamics.get("is_rival") and op <= _OPINION_COOL:
                    # A rival who is already held cool is not pushed colder
                    # twice over (the base band is cool or cold on its own).
                    return _relation_base_band(dynamics, random.Random(f"warmbase:{rid}|{oid}"))
                if op <= _OPINION_DISLIKES:
                    colder = 2
                elif op <= _OPINION_COOL:
                    colder = 1
                elif op > _OPINION_WARM:
                    colder = -1
            if reproach:
                colder = max(colder, 2)
            band = _shift_band(band, colder)
        except Exception:
            pass
    return band


def warmth_of(conn, rem_card: Dict[str, Any], oth_card: Dict[str, Any],
              dynamics: Dict[str, Any], seed: str) -> str:
    """The noun phrase for how `rem` holds `oth` (WARMTH_BANDS)."""
    return _band_phrase(warmth_band_of(conn, rem_card, oth_card, dynamics), seed)


def lens_for(rem_card: Dict[str, Any], state: Dict[str, Any], seed: str,
             romantic: bool = False) -> str:
    """The one trait that colours this telling, WITH its description ('' for a
    soul with no trait). The rememberer's k-th pair takes a dark trait (a
    hidden one, or one of DARK_TRAITS) only when k % 3 == 2; otherwise an
    unused light one. A pool that runs dry restarts; a soul with only dark
    traits uses them. Records the choice in state['lens']."""
    banned = _LENS_NEVER | _physical_traits() | (frozenset() if romantic else _DESIRE_TRAITS)
    entries: Dict[str, str] = {}
    hidden = set()
    for src, is_hidden in ((rem_card.get("visible_traits"), False),
                           (rem_card.get("hidden_traits"), True)):
        for e in src or []:
            n = _trait_name(e)
            if n and n not in banned and n not in entries:
                txt = str(e)
                if n in _condition_traits():
                    # the behaviour, never the clinical name; no description, no lens
                    desc = txt.split(" (", 1)[1].rstrip(") ").strip() if " (" in txt else ""
                    if not desc:
                        continue
                    txt = desc
                entries[n] = txt
                if is_hidden:
                    hidden.add(n)
    if not entries:
        return ""
    dark = sorted(n for n in entries if n in hidden or n in DARK_TRAITS)
    light = sorted(n for n in entries if n not in dark)
    used = state.setdefault("lens", [])
    rng = random.Random(seed)

    def _take(pool):
        free = [n for n in pool if n not in used]
        if not free:                                  # restart this pool
            used[:] = [n for n in used if n not in pool]
            free = list(pool)
        n = rng.choice(free)
        used.append(n)
        return entries[n]

    if state.get("k", 0) % 3 == 2 and dark:
        return _take(dark)
    return _take(light or dark)


def _deed_year(d: Dict[str, Any]) -> Optional[int]:
    from db import deeds
    dt = deeds.date_of_abs_or_none(d.get("minute"))
    return dt.year if dt else None


def _anchor_candidates(conn, a_card, b_card, this_year, romance_first) -> List[Tuple[str, Dict[str, str]]]:
    """(deed_id, {viewer_id: record line}) for every deed both souls were part
    of that lies inside their shared window and renders for BOTH, most
    memorable first. Never raises."""
    out: List[Tuple[str, Dict[str, str]]] = []
    try:
        from db import deed_record as rec
        from db import deed_catalog
        first, last = _pair_year_window(a_card, b_card, this_year)
        if first is None:
            return out
        ids = rec.pair_ids(conn, a_card["id"], b_card["id"])
        rows = rec._rows_for(conn, ids)
        # a day an earlier forge run minted (mint_day_deed) is a deed the model
        # wrote, not the record: exclude it by its EXACT id, recomputed here the
        # way mint_day_deed builds it, so no real Annals deed can match
        from db import annals
        forged = {annals.deed_id(k, "forge_day", *sorted((a_card["id"], b_card["id"])))
                  for k in set(_DAY_DEED_KIND.values())}
        scored = []
        for d in rows:
            if d.get("id") in forged:
                continue
            y = _deed_year(d)
            if y is None or y < first or y > last:
                continue
            spec = deed_catalog.CATALOG.get(d.get("kind") or "")
            if (spec is not None and getattr(spec, "family", "") in ("bond", "intimacy")
                    and romance_first is not None and y < romance_first):
                continue
            scored.append((-rec._salience(d), int(d.get("minute") or 0), d["id"]))
        scored.sort()
        for _s, _m, did in scored:
            la = rec.lines(conn, a_card["id"], [did], as_you=False)
            lb = rec.lines(conn, b_card["id"], [did], as_you=False)
            if la and lb and la[0] and lb[0]:
                out.append((did, {a_card["id"]: la[0], b_card["id"]: lb[0]}))
    except Exception as e:
        print(f"[edge_memory] anchor candidates skipped: {e}")
    return out


_PRINCIPAL_MIN_SALIENCE = 7


def _is_principal(role: str) -> bool:
    """A role that IS the deed (groom, bride, knight, lord, saviour, actor,
    partner...), not one that was only there (guest, mourner, witness...)."""
    from db.deed_record import _MINOR_ROLES
    return bool(role) and role not in _MINOR_ROLES


def _lover_since_year(a_card, b_card, this_year) -> Optional[int]:
    """The year the pair became lovers, as the dynamics' own status line tells
    it (the dealt secret year, else the dealt stand-in), else the adult floor."""
    a_id, b_id = a_card["id"], b_card["id"]
    since = _shared_secret_since(a_card.get("secret_entries"), b_id)         or _shared_secret_since(b_card.get("secret_entries"), a_id)         or _dealt_lover_since(a_card, b_card, a_id, b_id, this_year)
    try:
        return int(since) if since else _romance_first(a_card, b_card, this_year)
    except (TypeError, ValueError):
        return _romance_first(a_card, b_card, this_year)


def defining_day(conn, a_card, b_card, dynamics, this_year) -> Optional[Tuple[str, Dict[str, str]]]:
    """The pair's DEFINING DEED, if they have one: (id, {viewer_id: line}).

    A deed both souls hold a PRINCIPAL role in, catalogue salience >= 7 and
    inside their shared window (their own wedding, a knighting, a life saved);
    highest salience, then earliest. A pair of LOVERS has the affair itself:
    the intimacy deed between them (secret, so deed_record.render hides it; the
    parties always know) or, with none, the year they became lovers. Never
    raises; None when the pair has none. User 2026-10-20: a dramatic event
    must not lose to someone knitting in the pantry."""
    a_id, b_id = a_card["id"], b_card["id"]
    deed_hit = None
    affair = None
    began = None            # the pair's own `lovers_begun` deed (bf1031), if dealt
    first, last = _pair_year_window(a_card, b_card, this_year)
    if first is None:
        return None
    try:
        from db import deed_record as rec
        from db import deed_catalog
        pa, pb = rec._party_deeds(conn, a_id), rec._party_deeds(conn, b_id)
        rows = rec._rows_for(conn, sorted(set(pa) & set(pb)))
        scored = []
        for d in rows:
            y = _deed_year(d)
            if y is None or y < first or y > last:
                continue
            kind = d.get("kind") or ""
            spec = deed_catalog.CATALOG.get(kind)
            if kind == "lovers_begun":
                # the day they became lovers is on record: the telling and the
                # Deeds window name the same year (secret, so never a deed_hit)
                key = (int(d.get("minute") or 0), str(d["id"]))
                if began is None or key < began[2]:
                    began = (d["id"], y, key)
                continue
            if kind == "intimacy" and dynamics.get("is_lover"):
                rf = dynamics.get("romance_first")
                if rf is not None and y < rf:
                    continue
                key = (int(d.get("minute") or 0), str(d["id"]))
                if affair is None or key < affair[2]:
                    affair = (d["id"], y, key)
                continue
            if (kind == "intimacy" and dynamics.get("was_lover")
                    and not d.get("ongoing")
                    and pa.get(d["id"], "") in ("actor", "partner")
                    and pb.get(d["id"], "") in ("actor", "partner")):
                # LOVERS ONCE (Stage S, Argon finding 6b): their ended affair
                # (or the night) is the pair's own secret and defines them,
                # as a live affair defines lovers; the earliest of them.
                key = (int(d.get("minute") or 0), str(d["id"]))
                if affair is None or key < affair[2]:
                    affair = (d["id"], y, key)
                continue
            if (spec is None or not getattr(spec, "render_line", "")
                    or getattr(spec, "publicity", "") == "secret"):
                continue
            # their own betrothal and wedding define the pair whatever the
            # catalogue's salience (a betrothal is 5); everything else keeps
            # the threshold
            if (kind not in ("betrothal", "wedding")
                    and int(getattr(spec, "salience", 0) or 0) < _PRINCIPAL_MIN_SALIENCE):
                continue
            if not (_is_principal(pa.get(d["id"], "")) and _is_principal(pb.get(d["id"], ""))):
                continue
            scored.append((-int(spec.salience), int(d.get("minute") or 0), d["id"]))
        scored.sort()
        for _s, _m, did in scored:
            la = rec.lines(conn, a_id, [did], as_you=False)
            lb = rec.lines(conn, b_id, [did], as_you=False)
            if la and lb and la[0] and lb[0]:
                deed_hit = (did, {a_id: la[0], b_id: lb[0]})
                break
    except Exception as e:
        print(f"[edge_memory] defining deed skipped for {a_id}/{b_id}: {e}")
    lover = None
    if dynamics.get("is_lover"):
        try:
            if affair:
                y = affair[1]
                did = affair[0]
            elif began:
                y = began[1]
                did = began[0]
            else:
                y = _lover_since_year(a_card, b_card, this_year)
                did = f"lovers:{min(a_id, b_id)}|{max(a_id, b_id)}"
            rf = dynamics.get("romance_first")
            if y is not None and rf is not None and y < rf:
                y = None
            if y is not None and first <= y <= last:
                line = f"{y} · {a_card['name']} and {b_card['name']} became lovers"
                lover = (did, {a_id: line, b_id: line})
        except Exception as e:
            print(f"[edge_memory] lovers' day skipped for {a_id}/{b_id}: {e}")
    elif dynamics.get("was_lover") and affair and first <= affair[1] <= last:
        line = f"{affair[1]} · {a_card['name']} and {b_card['name']} lay together"
        lover = (affair[0], {a_id: line, b_id: line})
    if deed_hit is None and dynamics.get("is_spouse"):
        # A world with no Annals still dealt the wedding year (MARRIED_TO.wed):
        # a wife's telling turns on her own wedding, never on the affair.
        try:
            wy = _wed_year(conn, a_id, b_id)
            if wy is not None and first <= wy <= last:
                h, w = (a_card, b_card) if a_card.get("gender") == "Male" else (b_card, a_card)
                line = f"{wy} · {h['name']} wed {w['name']}"
                deed_hit = (f"wed:{min(a_id, b_id)}|{max(a_id, b_id)}", {a_id: line, b_id: line})
        except Exception as e:
            print(f"[edge_memory] wedding day skipped for {a_id}/{b_id}: {e}")
    if dynamics.get("is_spouse"):
        return deed_hit
    if dynamics.get("is_lover") or lover:
        return lover or deed_hit
    return deed_hit


def _invented_table(a_card, b_card, dynamics):
    """(table, tag) THE DAY is dealt from when no record deed serves: the cold
    table for a rival or a cool/cold holding on either side (a rival is never
    given a shared joke), the diary tables for children, else DAY_KINDS."""
    from db.gen_style import CARETAKER_TURNINGS, CHILD_TURNINGS, turning_kind
    ages = [x for x in (a_card.get("age"), b_card.get("age")) if isinstance(x, int)]
    kind = turning_kind(*(ages if len(ages) == 2 else (None, None)))
    if kind == "child":
        return CHILD_TURNINGS, "child"
    if kind == "caretaker":
        return CARETAKER_TURNINGS, "care"
    if (dynamics.get("is_rival") or dynamics.get("band_a") in ("cool", "cold")
            or dynamics.get("band_b") in ("cool", "cold")):
        return COLD_DAY_KINDS, "cold"
    return DAY_KINDS, "day"


def anchor_for(conn, a_card, b_card, dynamics, this_year, dealer) -> Tuple[str, str]:
    """THE DAY of one pair, the SAME day for both tellings (day_a, day_b).

    FIRST the pair's DEFINING DEED (defining_day), whatever the cadence, and
    counted as used only by its own principals: the check runs BEFORE the
    used-set, so a guest's pair cannot take a couple's wedding and the couple
    is not blocked because a guest used it first. Else chosen against the
    union of the days already given to either soul's other pairs, so a court's
    one boar hunt is not every pair's anchor. On a rememberer's k%3==1 pair
    (a's count), or when no record deed is free, a day is dealt instead
    (_invented_table); the table key is left in dynamics['day_kind'] so the
    forge can mint it as a deed afterwards (mint_day_deed)."""
    a_id, b_id = a_card["id"], b_card["id"]
    sa, sb = _dstate(dealer, a_id), _dstate(dealer, b_id)
    lo, hi = sorted((a_id, b_id))
    dynamics.pop("day_kind", None)
    dynamics.pop("day_defining", None)
    hit = defining_day(conn, a_card, b_card, dynamics, this_year)
    if hit:
        did, by_viewer = hit
        sa["days"].add(did)
        sb["days"].add(did)
        dynamics["day_defining"] = True
        return by_viewer[a_id], by_viewer[b_id]
    if dynamics.get("one_sided"):
        # A day taken from the record only (the child's birth is a deed): the
        # dealt-day tables are written for children old enough to have a
        # diary, not for a toddler, and nothing is invented for one.
        for did, by_viewer in _anchor_candidates(conn, a_card, b_card, this_year,
                                                 dynamics.get("romance_first")):
            sa["days"].add(did)
            sb["days"].add(did)
            return by_viewer[a_id], by_viewer[b_id]
        return "", ""
    taken = sa["days"] | sb["days"]
    if sa.get("k", 0) % 3 != 1:
        for did, by_viewer in _anchor_candidates(conn, a_card, b_card, this_year,
                                                 dynamics.get("romance_first")):
            if did in taken:
                continue
            sa["days"].add(did)
            sb["days"].add(did)
            return by_viewer[a_id], by_viewer[b_id]
    # A day of their own choosing.
    table, tag = _invented_table(a_card, b_card, dynamics)
    used = sa["kinds"] | sb["kinds"]
    free = [k for k in sorted(table) if f"{tag}:{k}" not in used]
    if not free:
        free = sorted(table)
    key = random.Random(f"day:{lo}|{hi}").choice(free)
    sa["kinds"].add(f"{tag}:{key}")
    sb["kinds"].add(f"{tag}:{key}")
    dynamics["day_kind"] = f"{tag}:{key}"
    phrase = ("a day of their own choosing, between the two of them alone: "
              + table[key])
    return phrase, phrase


def turn_for(band: str, state: Dict[str, Any], seed: str) -> str:
    """Where things stand now (VERDICT_TURNS): fond/easy draw the warm half,
    cool/cold the cool half, mixed either (seeded). Without replacement per
    rememberer; a spent half restarts."""
    rng = random.Random(seed)
    if band in ("fond", "easy"):
        half = "warm"
    elif band in ("cool", "cold"):
        half = "cool"
    else:
        half = rng.choice(("warm", "cool"))
    table = VERDICT_TURNS[half]
    used = state.setdefault("turns", set())
    free = [k for k in sorted(table) if f"{half}:{k}" not in used]
    if not free:
        for k in table:
            used.discard(f"{half}:{k}")
        free = sorted(table)
    key = rng.choice(free)
    used.add(f"{half}:{key}")
    return table[key]


def shape_for(state: Dict[str, Any], seed: str) -> str:
    """One TELLING_SHAPES entry per pair, none repeated across a rememberer's
    pairs until the table is spent."""
    used = state.setdefault("shapes", set())
    free = [k for k in sorted(TELLING_SHAPES) if k not in used]
    if not free:
        used.clear()
        free = sorted(TELLING_SHAPES)
    key = random.Random(seed).choice(free)
    used.add(key)
    return TELLING_SHAPES[key]


# WHAT THE FIRST WORDS OPEN ON. With the shape and length dealt, the tellings
# still fell into one opener: 10 of 16 began "I remember…" (farrowdaleshire
# bench, 2026-10-20). Dealt like the shape, without repeats per rememberer.
TELLING_OPENINGS = {
    "place": "a place, and who was standing in it",
    "held": "a thing held in the hand",
    "season": "the season and the weather of that year",
    "sound": "a sound that carried",
    "year": "the year, said plainly",
    "gift": "something the other gave or took",
    "age": "how old the rememberer was then",
    "table": "what was on the table",
    "name": "the other's name and what they were doing",
    "work": "the work that was being done",
}


def opening_for(state: Dict[str, Any], seed: str) -> str:
    used = state.setdefault("openings", set())
    free = [k for k in sorted(TELLING_OPENINGS) if k not in used]
    if not free:
        used.clear()
        free = sorted(TELLING_OPENINGS)
    key = random.Random(seed).choice(free)
    used.add(key)
    return TELLING_OPENINGS[key]


def _dead_band(conn, cid: str, roles, xid: str, dead_traits) -> str:
    """How a rememberer held someone now dead: an NPC's own opinion edge if
    the graph kept one, else the kin base band, shifted toward mixed/cool when
    the dead soul was a hard one (Callous, Sadistic, Wrathful, Vengeful)."""
    from db import familiarity as fam
    if "Player" not in (roles or []):
        try:
            if _has_regard(conn, cid, xid):
                return _opinion_band(int(fam.regard(conn, cid, xid).get("opinion") or 0))
        except Exception:
            pass
    rng = random.Random(f"deadband:{cid}|{xid}")
    band = _relation_base_band({"is_kin": True}, rng)
    if any(_trait_name(t) in _DEAD_DARK for t in dead_traits or []):
        band = rng.choice(("mixed", "cool"))
    return band


def their_dead_lines(conn, cid: str, roles=None, game_date: Optional[datetime.date] = None,
                     cap: int = 4, born_year: Optional[int] = None) -> List[str]:
    """The rememberer's dead parents, spouses, children and siblings, each as
    'Name, relation, died YEAR — held with {warmth phrase}' (the year omitted
    when none is known). Never raises; [] when nobody is dead."""
    out: List[str] = []
    try:
        cols = ("RETURN DISTINCT x.id, x.name, x.gender, x.died_on, x.visible_traits, "
                "x.hidden_traits, x.dob ORDER BY x.dob, x.id")
        dead = "WHERE coalesce(x.is_dead, false) = true"
        queries = [
            ("parent", f"MATCH (c:Character {{id: $cid}})-[:IS_CHILD_OF]->(x:Character) {dead} {cols}"),
            ("spouse", f"MATCH (c:Character {{id: $cid}})-[:MARRIED_TO]-(x:Character) {dead} {cols}"),
            ("spouse", f"MATCH (c:Character {{id: $cid}})-[:WIDOW_OF]-(x:Character) {dead} {cols}"),
            ("child", f"MATCH (c:Character {{id: $cid}})-[:IS_PARENT_OF]->(x:Character) {dead} {cols}"),
            ("sibling", f"MATCH (c:Character {{id: $cid}})-[:IS_CHILD_OF]->(p:Character)<-[:IS_CHILD_OF]-(x:Character) "
                        f"{dead} AND x.id <> $cid {cols}"),
        ]
        words = {"parent": ("father", "mother"), "spouse": ("husband", "wife"),
                 "child": ("son", "daughter"), "sibling": ("brother", "sister")}
        seen = set()
        for kind, q in queries:
            rows = None
            # `died_on` is a lazy column on an older world (a Binder error):
            # retry once without it, as the long_memories read does.
            for qq in (q, q.replace("x.died_on", "'' AS died_on")):
                try:
                    res = conn.execute(qq, {"cid": cid})
                    rows = []
                    while res.has_next():
                        rows.append(res.get_next())
                    break
                except Exception:
                    rows = None
            if rows is None:
                continue            # WIDOW_OF is a lazy table
            for xid, xname, xg, died_on, vt, ht, _dob in rows:
                if len(out) >= cap:
                    break
                if xid in seen or not xname:
                    continue
                seen.add(xid)
                fem = bool(xg and str(xg).strip().lower().startswith("f"))
                rel = words[kind][1 if fem else 0]
                year = None
                if died_on:
                    try:
                        year = died_on.year
                    except Exception:
                        year = None
                if year is None:
                    try:
                        from db import deeds
                        d = deeds.get(conn, deeds.death_id(xid))
                        dt = deeds.date_of_abs_or_none(d.get("minute")) if d else None
                        year = dt.year if dt else None
                    except Exception:
                        year = None
                when = f", died {year}" if year else ""
                # A death before the rememberer could remember anything (db.ages
                # NO_MEMORY_AGE) is not "held" with a trust built over years.
                from db.ages import NO_MEMORY_AGE
                if year and born_year is not None and year - born_year < NO_MEMORY_AGE:
                    out.append(f"{xname}, {rel}{when}, before they were old enough to remember")
                    continue
                band = _dead_band(conn, cid, roles, xid, list(vt or []) + list(ht or []))
                phrase = _band_phrase(band, f"dead:{cid}|{xid}")
                out.append(f"{xname}, {rel}{when} — held with {phrase}")
    except Exception as e:
        print(f"[edge_memory] their-dead skipped for {cid}: {e}")
    return out[:cap]


# THE PULL, NOTICED (user, 2026-10-20). Another soul's real attraction may be
# told in a telling as something the rememberer has NOTICED, neither returned
# nor refused: the player's feelings are the player's to decide in play, so no
# telling of the player's holds a pull of the player's own (an earlier draft
# rebuilt one from orientation, beauty and physical type; withdrawn by the
# user the same day). Lovers, spouses and concubines are the exception: HOW THE
# TWO STAND names them, and their tellings return it. Past lovers join them
# when the drama-arcs plan gives them deeds. An NPC rememberer's own pull rides
# its regard line already.
def pull_lines(conn, rem: Dict[str, Any], oth: Dict[str, Any], dynamics: Dict[str, Any]) -> List[str]:
    """The other's unspoken pull toward the rememberer, as a prompt line ([] for
    lovers, spouses and concubines, whose romance HOW THE TWO STAND names)."""
    if (dynamics.get("is_lover") or dynamics.get("was_lover") or dynamics.get("is_spouse")
            or dynamics.get("is_concubine")):
        return []
    from db.ages import ROMANCE_MIN
    if (rem.get("age") or 0) < ROMANCE_MIN or (oth.get("age") or 0) < ROMANCE_MIN:
        return []
    if dynamics.get("is_kin") or not _has_regard(conn, oth["id"], rem["id"]):
        return []
    from db import familiarity as fam
    from relationship_text import _ATTRACT_DRAWN
    if int(fam.regard(conn, oth["id"], rem["id"]).get("attraction", 0) or 0) > _ATTRACT_DRAWN:
        return [f"A pull {oth['name']} feels toward {rem['name']}, which {rem['name']} has noticed "
                f"and has neither returned nor refused"]
    return []


def deal_pair(conn, a_card: Dict[str, Any], b_card: Dict[str, Any],
              dynamics: Dict[str, Any], game_date: Optional[datetime.date],
              dealer: Dict[str, Any]) -> None:
    """Deal warmth, lens, day, turn, shape and lengths for both tellings into
    `dynamics` (..._a for the first rememberer, ..._b for the second), then
    count the pair against both souls in the dealer. Each deal is fenced: a
    failed one leaves its key out and the prompt simply omits its line."""
    a_id, b_id = a_card["id"], b_card["id"]
    this_year = (game_date or datetime.date(1066, 1, 1)).year
    sa, sb = _dstate(dealer, a_id), _dstate(dealer, b_id)

    def _try(label, fn):
        try:
            return fn()
        except Exception as e:
            print(f"[edge_memory] {label} skipped for {a_id}/{b_id}: {e}")
            return None

    for side, rem, oth, st in (("a", a_card, b_card, sa), ("b", b_card, a_card, sb)):
        r, o = rem["id"], oth["id"]
        band = _try("warmth", lambda: warmth_band_of(conn, rem, oth, dynamics))
        if band:
            dynamics[f"band_{side}"] = band
            dynamics[f"warmth_{side}"] = _band_phrase(band, f"warmth:{r}|{o}")
            turn = _try("turn", lambda: turn_for(band, st, f"turn:{r}|{o}"))
            if turn:
                dynamics[f"turn_{side}"] = turn
        lens = _try("lens", lambda: lens_for(rem, st, f"lens:{r}|{o}", romantic=bool(
            dynamics.get("is_lover") or dynamics.get("was_lover") or dynamics.get("is_spouse")
            or dynamics.get("is_concubine"))))
        if lens:
            dynamics[f"lens_{side}"] = lens
        shape = _try("shape", lambda: shape_for(st, f"shape:{r}|{o}"))
        if shape:
            opening = _try("opening", lambda: opening_for(st, f"open:{r}|{o}"))
            dynamics[f"shape_{side}"] = f"{shape}; it opens on {opening}" if opening else shape
        dynamics[f"len_{side}"] = random.Random(f"len:{r}|{o}").choice(PERSPECTIVE_LENGTHS)
        dynamics[f"vlen_{side}"] = random.Random(f"vlen:{r}|{o}").choice(VERDICT_LENGTHS)
    days = _try("day", lambda: anchor_for(conn, a_card, b_card, dynamics, this_year, dealer))
    if days:
        dynamics["day_a"], dynamics["day_b"] = days
    for side, rem, oth in (("a", a_card, b_card), ("b", b_card, a_card)):
        pulls = _try("pull", lambda: pull_lines(conn, rem, oth, dynamics))
        if pulls:
            dynamics[f"pull_{side}"] = pulls
    sa["k"] = sa.get("k", 0) + 1
    sb["k"] = sb.get("k", 0) + 1


def _rivalry_ground(a_id: str, b_id: str, conn=None) -> str:
    """The ground of a rivalry. The pair's own record wins (drama arcs): a
    rivalry_begun or falling_out deed carries the quarrel as its `what`, so the
    telling and the Deeds window name the same one. Deed.facts is comma-free,
    so a record that matches the dealt ground word for word gives the dealt
    ground back with its commas. No deed, or no connection: the dealt ground."""
    from db.gen_style import deal_distinct
    lo, hi = (a_id, b_id) if a_id < b_id else (b_id, a_id)
    dealt = deal_distinct(_RIVALRY_GROUNDS, f"rivalry:{lo}|{hi}", 1)[0]
    if conn is None:
        return dealt
    try:
        rows = conn.execute(
            "MATCH (a:Character {id: $a})-[:INVOLVED_IN]->(d:Deed)<-[:INVOLVED_IN]-"
            "(b:Character {id: $b}) WHERE d.kind IN ['rivalry_begun', 'falling_out'] "
            "RETURN d.kind, d.facts, d.minute, d.id ORDER BY d.minute DESC, d.id",
            {"a": a_id, "b": b_id})
        found = []
        while rows.has_next():
            found.append(rows.get_next())
        # the LATEST of the pair's rivalry deeds names the quarrel that stands
        for _kind, facts, _m, _id in found:
            for f in (facts or "").split(","):
                if f.startswith("what:") and f[5:].strip():
                    what = f[5:].strip()
                    if " ".join(dealt.replace(",", " ").split()) == what:
                        return dealt
                    return what
    except Exception:
        pass
    return dealt


def _observable_for(rem_id: str, oth_id: str) -> str:
    from db.gen_style import deal_distinct
    return deal_distinct(_OBSERVABLES, f"edge_eye:{rem_id}|{oth_id}", 1)[0]


_NAME_STYLE_WORDS = {
    "count", "countess", "duke", "duchess", "king", "queen", "lord", "lady",
    "sir", "earl", "prince", "princess", "bishop", "abbot", "father", "brother",
    "sister", "baron", "baroness", "dame", "master", "mistress", "abbess",
    "of", "the", "de", "le", "la", "du", "von", "van",
}


def _name_tokens(full_name: str) -> List[str]:
    """The tokens of a name a memory could plausibly use — styles and
    particles stripped, so "Count Sebbi of Redfern" matches on Sebbi or
    Redfern and never on "of"."""
    out = []
    for tok in re.findall(r"[A-Za-zÀ-ÿ']+", str(full_name or "")):
        t = tok.strip("'").lower()
        if len(t) >= 3 and t not in _NAME_STYLE_WORDS:
            out.append(t)
    return out


def _memories_naming(rem: Dict[str, Any], oth: Dict[str, Any]) -> List[str]:
    """The rememberer's own long memories that name the other soul, as dated
    lines. Their memories that do NOT name the other are left out: they are
    the rememberer's private life and would only crowd the prompt.

    THE SEARCH READS BOTH TEXTS, THE PROMPT GETS ONLY ONE. A memory's one-line
    deed often does not carry the name that its five-sentence perspective
    does, so the match is made against both — but the line handed over is
    always the one-sentence `text`. The perspective is the inside of the
    rememberer at length; it never enters a pair prompt, and a five-sentence
    fixed event would be retold rather than agreed with."""
    toks = _name_tokens(oth.get("name"))
    if not toks:
        return []
    lines = []
    for m in rem.get("long_memories") or []:
        low = (str(m.get("text") or "") + " " +
               str(m.get("narrative") or "")).lower()
        if any(re.search(rf"\b{re.escape(t)}\b", low) for t in toks):
            year = m.get("year")
            lines.append(f"- {('In ' + str(year) + ': ') if year else ''}{m['text']}")
    return lines


def _shared_secret_since(entries, other_id: str):
    """The dealt year a two-way secret with `other_id` began, if the entry
    carries one."""
    for e in entries or []:
        if isinstance(e, dict) and e.get("with") == other_id and e.get("since"):
            return e.get("since")
    return None


# THE PAIR'S RECORD, CAPPED (user, 2026-10-20: "it's having to try and squeeze
# a lot in"). Siblings share every family funeral, feast and hunt; twelve lines
# crowded the telling. The most salient few (deed_record.lines ranks by
# salience when capped) plus THE DAY, which rides on its own line.
_RECORD_CAP = 3

# A CARD WITH NO DESIRE IN IT, for a pair that is not lovers (user, 2026-10-20:
# "we aren't lovers but it says we slept together"). Keeping desire traits off
# the LENS was not enough: the rememberer's whole card still carried
# Incestuous, Lustful and a secret about ANOTHER sister, and the model carried
# that desire into every sister's telling. For a non-romantic pair the card
# drops the desire traits, any secret that is a romance with someone else, and
# goals or a private face that speak of desire.
_DESIRE_WORDS = re.compile(r"\b(desire|lust|bed|bedding|body|bodies|forbidden|heart and body|passion|"
                           r"embrace|touch|longing|lover|flesh)\w*", re.I)


def _without_desire(rem: Dict[str, Any], oth: Dict[str, Any]) -> Dict[str, Any]:
    card = dict(rem)
    for key in ("visible_traits", "hidden_traits"):
        card[key] = [t for t in (rem.get(key) or []) if _trait_name(t) not in _DESIRE_TRAITS]
    romance_kinds = {"Adulterer", "Incestuous", "Against Nature", "Secret Child"}
    for e in rem.get("secret_entries") or []:
        if (isinstance(e, dict) and e.get("kind") in romance_kinds
                and e.get("with") and e.get("with") != oth.get("id")):
            card["secret"] = ""
            break
    card["goals"] = [g for g in (rem.get("goals") or []) if not _DESIRE_WORDS.search(str(g))]
    if card.get("private_face") and _DESIRE_WORDS.search(str(card["private_face"])):
        card["private_face"] = ""
    return card


def _common_sections(rem: Dict[str, Any], oth: Dict[str, Any], status: str,
                     rem_regard: List[str], places: List[str], oth_kin: List[str],
                     game_date: Optional[datetime.date],
                     romance_first: Optional[int] = None,
                     record: Optional[List[str]] = None,
                     warmth: str = "", lens: str = "", day: str = "", turn: str = "",
                     shape: str = "", length: Optional[int] = None,
                     verdict_length: Optional[int] = None,
                     pulls: Optional[List[str]] = None,
                     romantic: bool = False) -> List[str]:
    rem_card = rem if romantic else _without_desire(rem, oth)
    parts = [f"### THE REMEMBERER, WHOLE: {rem['name']}", format_card_text(rem_card, interior=True)]
    parts.append(f"\n### THE OTHER, AS {rem['name'].upper()} SEES THEM: {oth['name']}")
    parts.append(format_card_text(_exterior_view(oth, rem['id']), interior=False))
    if oth_kin:
        parts.append(f"\n### KIN OF {oth['name'].upper()} THAT {rem['name'].upper()} KNOWS OF:")
        parts.extend(oth_kin)
    held = _memories_naming(rem, oth)
    if held:
        parts.append(f"\n### WHAT {rem['name'].upper()} ALREADY HOLDS IN MEMORY OF {oth['name'].upper()} "
                     "(these happened, in these years; the history agrees with them and does not retell them):")
        parts.extend(held)
    parts.append("\n### HOW THE TWO STAND:")
    parts.append(f"- {status}.")
    if rem_regard:
        parts.append(f"- What {rem['name']} carries toward {oth['name']}: {', '.join(rem_regard)}.")
    for ln in pulls or []:
        parts.append(f"- {ln}.")
    # The stage prompts name these seven by their capitals (THE WARMTH, THE LENS,
    # THE DAY, THE TURN, THE SHAPE, THE LENGTH): the lines MUST carry the names.
    # Each is dealt (deal_pair); a deal that failed is simply an absent line.
    if warmth:
        parts.append(f"- THE WARMTH, how {rem['name']} holds {oth['name']}: {warmth}.")
    if lens:
        parts.append(f"- THE LENS, the part of {rem['name']}'s nature that colours this telling: {lens}.")
    if day:
        parts.append(f"- THE DAY this telling turns on: {day}.")
    if turn:
        parts.append(f"- THE TURN, where things stand now, the ground of the verdict: {turn}.")
    if shape:
        parts.append(f"- THE SHAPE of this telling: {shape}.")
    if length:
        v = (f", and the verdict {verdict_length} sentence{'' if verdict_length == 1 else 's'}"
             if verdict_length else "")
        parts.append(f"- THE LENGTH: {length} sentences{v}.")
    parts.append(f"- The thing about {oth['name']} that {rem['name']}'s eye always comes back to: "
                 f"{_observable_for(rem['id'], oth['id'])}.")
    # THE RECORD (Past as Deeds, 2026-10-19). The house's own record of what
    # both were part of, from the Deed store, as the remembrer may name it.
    # The model used to invent the great events of a shared life (a wedding,
    # a son, a burial) from ages alone; now it tells these. Births, deaths,
    # weddings and losses between them come only from here.
    if record:
        parts.append(f"\n### THE RECORD OF WHAT {rem['name'].upper()} AND {oth['name'].upper()} "
                     "WERE BOTH PART OF (it happened, in that year; any birth, death, wedding, "
                     "loss or great occasion the telling names between them is one of these; "
                     "beyond THE DAY, any of them may be named in passing or left out):")
        parts.extend(f"- {ln}" for ln in record)
    if places:
        parts.append("\n### THE GROUND THEY SHARE (the only places that exist):")
        parts.extend(f"- {p}" for p in places)
    d = game_date or datetime.date(1066, 1, 1)
    parts.append(f"\n### TODAY: {d.strftime('%B %Y')}. {rem['name']} is {rem['age']}; {oth['name']} is {oth['age']}.")
    parts.append(_year_window_block(rem, oth, d.year, romance_first))
    return parts


# The youngest a shared history may begin. Below this a soul remembers nothing
# it could later tell — db.ages has the canon for the memory floor; this is the
# same idea applied to a REMEMBERED history rather than a lived one.
_MEMORY_FLOOR = 6

# ONE-SIDED PAIRS (user 2026-11-03): a parent (or older kin) remembers a child
# under db.ages.NO_MEMORY_AGE; the child remembers nothing and gets no memory
# row. The three prompt strings below are the orchestrator's to write; they are
# empty until then (empty leaves the prompt as a two-sided pair's, except for
# the year window opening at the child's birth).
# PROMPT TEXT: orchestrator to write. Appended to the STAGE 1 system prompt of a
# one-sided pair: tells the model the other soul is a small child who remembers
# nothing, and that this is the PARENT's recollection of the child alone.
_ONE_SIDED_SYSTEM_NOTE = (
    "\n\n### ONLY ONE OF THEM REMEMBERS: the second soul in this pair is a small "
    "child, too young to keep any memory at all. Write the first soul's recollection "
    "of the child alone - what they saw, did and felt in one moment with the little "
    "one, as a parent or kin keeps it. Give the child no perspective, no remembered "
    "thoughts and no memory of their own.")
# PROMPT TEXT: orchestrator to write. Appended to the stage 1 USER prompt of a
# one-sided pair. str.format fields available: {rem} (the one who remembers),
# {child}, {age}.
_ONE_SIDED_USER_NOTE = (
    "\n{child} is a small child and will remember none of this; only {rem} remembers it.")
# PROMPT TEXT: orchestrator to write. The tail of THE YEARS clause for a
# one-sided pair (see _year_window_block).
_ONE_SIDED_YEARS_NOTE = (
    " The first of those years is the child's birth: the birth itself may be the "
    "moment remembered, and nothing in it falls before the child was born.")


def _one_sided_user_note(rem, oth) -> str:
    """The user-prompt line for a one-sided pair (rem remembers; oth, a child
    under NO_MEMORY_AGE, does not). Empty until the orchestrator writes it."""
    if not _ONE_SIDED_USER_NOTE:
        return ""
    return _ONE_SIDED_USER_NOTE.format(rem=rem["name"], child=oth["name"], age=oth.get("age"))


def _pair_year_window(rem, oth, this_year):
    """(first_year, last_year) in which these two could BOTH have been present
    for something worth remembering — or (None, None) if no such year exists."""
    def _born(card):
        raw = card.get("dob")
        try:
            return int(str(raw)[:4])
        except (TypeError, ValueError):
            age = card.get("age")
            return this_year - int(age) if isinstance(age, int) else None
    b_r, b_o = _born(rem), _born(oth)
    if b_r is None or b_o is None:
        return None, None
    if rem.get("memoryless") or oth.get("memoryless"):
        # ONE-SIDED PAIR (user 2026-11-03): one of them is under NO_MEMORY_AGE
        # and remembers nothing, but the other remembers THEM, from the day
        # they were born. The shared-years floor exists to keep an infant from
        # holding a memory; here the infant holds none, so the parent's window
        # opens at the child's birth.
        first = max(b_r, b_o)
        return (first, this_year) if first <= this_year else (None, None)
    first = max(b_r, b_o) + _MEMORY_FLOOR
    return (first, this_year) if first <= this_year else (None, None)


def _year_window_block(rem, oth, this_year, romance_first=None):
    """THE YEARS, COUNTED FOR THE MODEL RATHER THAN BY IT.

    This clause used to hand over two birth years and the rule — "a person's age
    in any year is that year less the year of their birth" — and ask for turning
    points derived from it. That is three chained subtractions, and the model
    cannot do one: world fenwickwold (2026-09-07) dated a turning point of the
    player's to 1038, four years before he was born, and the player read a
    memory of himself as an infant. It is the same lesson the cards already
    learned once when they started carrying birth years at all — carried one
    step further, because a birth year is still a sum waiting to be got wrong.

    So the window is COMPUTED and stated as literal numbers, and both ends carry
    both ages, which is every subtraction the account actually needs.
    """
    first, last = _pair_year_window(rem, oth, this_year)
    if first is None:
        return (f"\n### THE YEARS: use only the year {this_year}. "
                "One of them is too newly come into the world for any earlier year.")
    def _age_in(card, year):
        try:
            return year - int(str(card.get("dob"))[:4])
        except (TypeError, ValueError):
            return None
    a1, a2 = _age_in(rem, first), _age_in(oth, first)
    ages_then = ""
    if a1 is not None and a2 is not None:
        # EVERY YEAR, NOT TWO ENDS (10-18 bug inbox). Given only the window's
        # ends, the model still subtracted for the years between and got them
        # wrong: "in 1060, when she was thirty and I but sixteen" for a man
        # born in 1040. The whole table is a few hundred tokens; a wrong age
        # in a memory is a lie the player reads beside the true one.
        # The present year is the dossier's own age (the game opens on
        # 1 January, before most birthdays), so the table never contradicts it.
        def _at(card, y):
            return card.get("age") if y == this_year and card.get("age") is not None else _age_in(card, y)
        rows = "; ".join(f"{y}: {_at(rem, y)} and {_at(oth, y)}"
                         for y in range(first, last + 1))
        ages_then = (f" Their ages in each year, {rem['name']}'s first and "
                     f"{oth['name']}'s second, so no age is ever worked out: {rows}.")
    # THE ROMANCE LINE, COUNTED TOO (2026-09-30). The rule below alone left the
    # model to find the year both turned sixteen, and it put lovers at 14 and 16.
    romance = ""
    if romance_first is not None and romance_first > first:
        r1, r2 = _age_in(rem, romance_first), _age_in(oth, romance_first)
        romance = (f" Nothing of courting, love, bedding or marriage passes between them "
                   f"before {romance_first}"
                   + (f", when {rem['name']} was {r1} and {oth['name']} was {r2}"
                      if r1 is not None and r2 is not None else "")
                   + "; any year before that is a childhood year for this pair.")
    if rem.get("memoryless") or oth.get("memoryless"):
        # PROMPT TEXT: orchestrator to write. The two-sided rule below (no year
        # before the window, "an infant who remembers nothing", births only when
        # BOTH had reached their adult year) is wrong for a one-sided pair: the
        # child's own birth is the first thing the parent remembers. Write the
        # years clause for it in _ONE_SIDED_YEARS_NOTE.
        return (f"\n### THE YEARS: every turning point falls in {first} or later and in "
                f"{last} or earlier.{ages_then}" + _ONE_SIDED_YEARS_NOTE)
    return (f"\n### THE YEARS: every turning point falls in {first} or later and in "
            f"{last} or earlier. No year before {first} exists for these two — one of "
            f"them was not yet born, or was an infant who remembers nothing.{ages_then} "
            f"A marriage, a bedding or a birth falls only in a year when BOTH had "
            f"reached their {_ADULT_AGE_WORD} year.{romance}")


# PROMPT TEXT (the verb fence brief, 2026-11-10): the last line of each
# telling's user prompt. A recollection is spoken ABOUT the other, to someone
# who was not there - never TO them. The pronoun is the other's, from the card
# (_pronouns, as the cards themselves take it).
def _telling_line(rem, oth) -> str:
    pron = _pronouns(oth.get("gender"))["subject"]
    return (f"In {rem['name']}'s own telling (the 'perspective' and the 'verdict'), "
            f"{rem['name']} is 'I', and {oth['name']} is '{pron}': spoken about, "
            f"to a listener who was not there.")


def build_stage1_prompt(a_card, b_card, dynamics, places, b_kin, game_date=None,
                        note="") -> str:
    parts = _common_sections(a_card, b_card, dynamics["status"], dynamics["regard_a_to_b"],
                             places, b_kin, game_date, dynamics.get("romance_first"),
                             dynamics.get("record_a"),
                             warmth=dynamics.get("warmth_a", ""), lens=dynamics.get("lens_a", ""),
                             day=dynamics.get("day_a", ""), turn=dynamics.get("turn_a", ""),
                             shape=dynamics.get("shape_a", ""), length=dynamics.get("len_a"),
                             verdict_length=dynamics.get("vlen_a"), pulls=dynamics.get("pull_a"),
                             romantic=bool(dynamics.get("is_lover") or dynamics.get("is_spouse") or dynamics.get("is_concubine") or dynamics.get("was_lover")))
    parts.append(f"\n### THE TASK:\nWrite the chronicler's account and {a_card['name']}'s own telling of "
                 f"the years with {b_card['name']}. Return the JSON object.")
    if note:
        # The one-sided pair's note (build_pair_payload) rides here, so the
        # telling line below stays the prompt's last.
        parts.append(note)
    parts.append(_telling_line(a_card, b_card))
    return "\n".join(parts)


def build_stage2_prompt(a_card, b_card, dynamics, places, a_kin, stage1: Dict[str, Any], game_date=None) -> str:
    parts = _common_sections(b_card, a_card, dynamics["status"], dynamics["regard_b_to_a"],
                             places, a_kin, game_date, dynamics.get("romance_first"),
                             dynamics.get("record_b"),
                             warmth=dynamics.get("warmth_b", ""), lens=dynamics.get("lens_b", ""),
                             day=dynamics.get("day_b", ""), turn=dynamics.get("turn_b", ""),
                             shape=dynamics.get("shape_b", ""), length=dynamics.get("len_b"),
                             verdict_length=dynamics.get("vlen_b"), pulls=dynamics.get("pull_b"),
                             romantic=bool(dynamics.get("is_lover") or dynamics.get("is_spouse") or dynamics.get("is_concubine") or dynamics.get("was_lover")))
    moments = stage1.get("defining_moments") or []
    if isinstance(moments, str):
        moments = [moments]
    parts.append("\n### WHAT PASSED BETWEEN THEM (the chronicler's account):")
    parts.append(str(stage1.get("shared_history") or "").strip())
    if moments:
        parts.append("\n### ITS TURNING POINTS:")
        parts.extend(f"- {m}" for m in moments if m)
    parts.append(f"\n### THE TASK:\nWrite {b_card['name']}'s own telling of those same years with "
                 f"{a_card['name']}. Return the JSON object.")
    parts.append(_telling_line(b_card, a_card))
    return "\n".join(parts)


# Kept so the harness's report keeps rendering; the game uses the two stages.
def build_kv_cache_user_prompt(a_card, b_card, dynamics, locations, b_kin) -> str:
    return build_stage1_prompt(a_card, b_card, dynamics, locations, b_kin)


def build_pair_payload(conn, a_id: str, b_id: str, game_date: Optional[datetime.date] = None,
                       dealer: Optional[Dict[str, Any]] = None) -> Optional[Dict[str, Any]]:
    """Everything both calls need, compiled on the caller's thread (Kuzu reads
    stay off the worker pool). The stage-2 prompt is finished at call time
    because it needs stage 1's account.

    `dealer` is the forge's ONE shared deal state (see deal_pair): pass the same
    dict for every pair of a run, sequentially. None deals this pair afresh."""
    a_card = build_full_character_card(conn, a_id, game_date=game_date)
    b_card = build_full_character_card(conn, b_id, game_date=game_date)
    if not a_card or not b_card:
        return None

    # ONE-SIDED (user 2026-11-03): b is under NO_MEMORY_AGE and a is not. a
    # remembers b; b remembers nothing. Marked on the card BEFORE anything reads
    # the window. (If a is the small one the pair stays as it always was.)
    from db.ages import NO_MEMORY_AGE as _NMA
    one_sided = (isinstance(b_card.get("age"), int) and b_card["age"] < _NMA
                 and isinstance(a_card.get("age"), int) and a_card["age"] >= _NMA)
    if one_sided:
        b_card["memoryless"] = True

    locations = get_local_locations(conn, a_id)
    if not locations:
        locations = get_local_locations(conn, b_id)
    b_kin = get_thin_kin_and_peers(conn, b_id, exclude_ids={a_id}, viewer_id=a_id)
    a_kin = get_thin_kin_and_peers(conn, a_id, exclude_ids={b_id}, viewer_id=b_id)
    dynamics = get_relationship_dynamics(conn, a_id, b_id, a_card, b_card, game_date=game_date)
    if one_sided:
        dynamics["one_sided"] = True
    # Each side tells the shared record with the names IT knows (third person:
    # the prompt names its remembrer). A world with no Annals gives [] and the
    # section is simply absent.
    try:
        from db import deed_record as _rec
        dynamics["record_a"] = _rec.pair_record(conn, a_id, b_id, viewer=a_id, as_you=False, limit=_RECORD_CAP)
        dynamics["record_b"] = _rec.pair_record(conn, a_id, b_id, viewer=b_id, as_you=False, limit=_RECORD_CAP)
    except Exception as e:
        print(f"[edge_memory] record skipped for {a_id}/{b_id}: {e}")
        dynamics["record_a"] = dynamics["record_b"] = []
    # Warmth, lens, day, turn, shape and length for both tellings.
    deal_pair(conn, a_card, b_card, dynamics, game_date, {} if dealer is None else dealer)

    # Turn-0 pairs reach down to children (select_turn0_pairs takes living
    # children from NO_MEMORY_AGE up), so the licence is gated on BOTH souls
    # being grown — the same line soul.py draws when it withholds MATURE_CONTENT
    # from a child sheet. A missing age reads as a child and gets the plain
    # prompt; the safe side of an unknown is the quiet one.
    both_grown = ((a_card.get("age") or 0) >= _ADULT_AGE
                  and (b_card.get("age") or 0) >= _ADULT_AGE)

    # The one-sided note goes in before the telling line (the prompt's last),
    # where it used to be appended after THE TASK.
    s1_user = build_stage1_prompt(a_card, b_card, dynamics, locations, b_kin, game_date,
                                  note=(_one_sided_user_note(a_card, b_card)
                                        if one_sided else ""))
    s1_system = STAGE1_SYSTEM_ADULT if both_grown else STAGE1_SYSTEM
    if one_sided:
        s1_system = s1_system + _ONE_SIDED_SYSTEM_NOTE

    return {
        "one_sided": one_sided,
        "person_a": a_card,
        "person_b": b_card,
        "dynamics": dynamics,
        "locations": locations,
        "b_kin": b_kin,
        "a_kin": a_kin,
        "game_date": game_date,
        "both_grown": both_grown,
        "system_prompt": s1_system,
        "user_prompt": s1_user,
        "stage2_system": STAGE2_SYSTEM_ADULT if both_grown else STAGE2_SYSTEM,
    }


_LEAK_STOP = set("""
the and that when with from into over under were was for her his she he him
they them their our your this those these have had has been being about
after before while then than very more most some what which who whom whose
would could should there where never always every other another
""".split())


def _leak_words(s) -> set:
    return {w for w in re.findall(r"[a-z]{5,}", str(s or "").lower()) if w not in _LEAK_STOP}


def _secret_leak(text: str, secret: str, given: str = "", floor: int = 3) -> bool:
    """Does one soul's telling retell the OTHER's secret? Mechanical: three
    or more distinctive content words shared with the secret and the line is
    a retelling. With the two-call split the other's secret is never in the
    prompt, so this is the belt on the braces — it catches a shared_history
    that happened to reconstruct one.

    Words the teller was GIVEN (`given` = their prompt) cannot be evidence: a
    secret that names the keep, the harvest and the count matched every
    telling about the keep at harvest (2 false drops in 14, earth-11)."""
    if not text or not secret or secret == "None":
        return False
    tell = _leak_words(secret) - _leak_words(given)
    return len(_leak_words(text) & tell) >= floor


def ensure_memory_node_narrative_column(conn):
    """Ensure MemoryNode carries the lazy columns the long memories need:
    `narrative` (the long perspective) and `moments` (the dated turning
    points a pair's history was built on, stored as a JSON list of short
    titles). Idempotent, and silent on a database that will not take them."""
    if conn.__dict__.get("_sov_ddl_memory_narrative"):
        return
    try:
        res = conn.execute("CALL TABLE_INFO('MemoryNode') RETURN *")
        cols = set()
        while res.has_next():
            cols.add(res.get_next()[1])
        if "narrative" not in cols:
            conn.execute("ALTER TABLE MemoryNode ADD narrative STRING DEFAULT ''")
        if "moments" not in cols:
            # DEFAULT '' (it was bare STRING until 2026-10-05): a MemoryNode
            # CREATE that leaves it out then inserts '', not NULL — see
            # schema.POST_BIRTH_MIGRATIONS and null_insert_probe.
            conn.execute("ALTER TABLE MemoryNode ADD moments STRING DEFAULT ''")
        if "deed_id" not in cols:
            # Past as Deeds: the Deed a memory is OF ('' = none), written ''
            # by every MemoryNode CREATE (schema.POST_BIRTH_MIGRATIONS).
            conn.execute("ALTER TABLE MemoryNode ADD deed_id STRING DEFAULT ''")
        conn.__dict__["_sov_ddl_memory_narrative"] = True
    except Exception:
        pass


def _moments_json(raw) -> Optional[str]:
    """The defining moments of a pair's history as a JSON list of strings, or
    None for nothing worth storing. Stage 1 answers with a list of short
    titles; a model that answers with one bare string means one moment, and
    anything that is not a string is not a title."""
    if isinstance(raw, str):
        raw = [raw]
    if not isinstance(raw, list):
        return None
    out = []
    for item in raw:
        if isinstance(item, str) and item.strip():
            out.append(item.strip())
        if len(out) >= 4:
            break
    return json.dumps(out) if out else None


def _as_text(raw, cap=None) -> str:
    """One LLM field as PLAIN TEXT, whatever shape the model chose.

    `_moments_json` above has always known that a model answers a list field
    with a bare string sometimes. The reverse is just as true and was NOT
    guarded: asked for a paragraph, the dense 31B sometimes answers with a
    ONE-ELEMENT LIST. That went to Kuzu untouched, the STRING column stringified
    it, and the player read their own memory with the brackets still on —
    `["I look at Kenneth and I see a man who lets the dust settle…"]`, and in a
    second record the Python-repr flavour with single quotes. Two of eleven
    narrations in world fenwickwold, 2026-09-07.

    A list is joined (a model that splits a paragraph into sentences meant one
    paragraph); a dict contributes its values; anything else is str()'d. Never
    returns None — the callers chain these with `or`.
    """
    if raw is None:
        return ""
    if isinstance(raw, str):
        text = raw.strip()
        # A STRING THAT IS ITSELF A LIST LITERAL. Two ways one gets here, and
        # the real world produced both: the model emitted its array as TEXT
        # (`["I look at Kenneth…"]`, double quotes — JSON), or something
        # upstream already str()'d a real list (`['You ask of Gowan…']`, single
        # quotes — a Python repr). Unwrap either, but ONLY when it actually
        # parses to a list, so a sentence that merely opens with a bracket is
        # left alone.
        if len(text) > 1 and text[0] == "[" and text[-1] == "]":
            import ast
            for _parse in (json.loads, ast.literal_eval):
                try:
                    inner = _parse(text)
                except Exception:
                    continue
                if isinstance(inner, (list, tuple)):
                    return _as_text(inner, cap)
                break
    elif isinstance(raw, (list, tuple)):
        text = " ".join(_as_text(x) for x in raw if x is not None)
    elif isinstance(raw, dict):
        text = " ".join(_as_text(x) for x in raw.values() if x is not None)
    else:
        text = str(raw)
    text = " ".join(text.split())          # collapse the joins' double spaces
    return text[:cap] if cap else text


def write_edge_memories(
    conn,
    a_id: str,
    b_id: str,
    data: Dict[str, Any],
    game_date: Optional[datetime.date] = None
) -> Tuple[str, str]:
    """Persist generated bidirectional edge memories into Kuzu.
    
    Creates:
    - m1: MemoryNode owned by a_id ABOUT b_id
        subjective_summary = data["summary_a_to_b"]
        narrative = data["person_a_perspective"]
    - m2: MemoryNode owned by b_id ABOUT a_id
        subjective_summary = data["summary_b_to_a"]
        narrative = data["person_b_perspective"]

    Both carry the SAME `moments`: stage 1's dated turning points, the shared
    events the two accounts were written from. They are one history, so the
    list is not split between the two sides.

    A ONE-SIDED pair (data["one_sided"], set by generate_pair) writes m1 only:
    B is a child under db.ages.NO_MEMORY_AGE and holds no memory of anyone.
    It returns (m1_id, "").

    Returns (m1_id, m2_id).
    """
    import uuid
    ensure_memory_node_narrative_column(conn)
    # A DECADE OF HISTORY IS NOT THE MORNING'S EVENT. Stamped on the start date
    # these outranked and out-dated every real memory the world had; a year
    # back puts them where the decay curves and the dated lists expect a
    # standing to sit.
    mem_date = (game_date or datetime.date(1066, 1, 1)) - datetime.timedelta(days=365)
    
    m1_id = f"mem_edge_{uuid.uuid4().hex[:12]}"
    m2_id = f"mem_edge_{uuid.uuid4().hex[:12]}"
    
    # EVERY field coerced before it is read, not just stored — the old
    # `data.get("person_a_perspective", "")[:200]` sliced the LIST when the
    # model handed one over, so the summary silently became a list too.
    persp_a = _as_text(data.get("person_a_perspective"))
    persp_b = _as_text(data.get("person_b_perspective"))
    sum_a = _as_text(data.get("summary_a_to_b")) or persp_a[:200]
    sum_b = _as_text(data.get("summary_b_to_a")) or persp_b[:200]
    persp_a = persp_a or sum_a
    persp_b = persp_b or sum_b
    moments = _moments_json(data.get("defining_moments"))

    # 1. Memory for A about B
    conn.execute(
        "CREATE (m:MemoryNode {id: $id, subjective_summary: $sum, narrative: $narr, "
        "moments: $moments, "
        "memory_type: 'edge_history', current_date: $date, current_time: 480, "
        "importance: 8, emotional_resonance: 8, deed_id: ''})",
        {"id": m1_id, "sum": sum_a, "narr": persp_a, "moments": moments or "",
         "date": mem_date}
    )
    conn.execute("MATCH (a:Character {id: $aid}), (m:MemoryNode {id: $mid}) CREATE (a)-[:HAS_MEMORY]->(m)", {"aid": a_id, "mid": m1_id})
    conn.execute("MATCH (m:MemoryNode {id: $mid}), (b:Character {id: $bid}) CREATE (m)-[:ABOUT_CHARACTER]->(b)", {"mid": m1_id, "bid": b_id})
    
    if data.get("one_sided"):
        # B is under NO_MEMORY_AGE: A remembers B, B remembers nothing.
        return m1_id, ""

    # 2. Memory for B about A
    conn.execute(
        "CREATE (m:MemoryNode {id: $id, subjective_summary: $sum, narrative: $narr, "
        "moments: $moments, "
        "memory_type: 'edge_history', current_date: $date, current_time: 480, "
        "importance: 8, emotional_resonance: 8, deed_id: ''})",
        {"id": m2_id, "sum": sum_b, "narr": persp_b, "moments": moments or "",
         "date": mem_date}
    )
    conn.execute("MATCH (b:Character {id: $bid}), (m:MemoryNode {id: $mid}) CREATE (b)-[:HAS_MEMORY]->(m)", {"bid": b_id, "mid": m2_id})
    conn.execute("MATCH (m:MemoryNode {id: $mid}), (a:Character {id: $aid}) CREATE (m)-[:ABOUT_CHARACTER]->(a)", {"mid": m2_id, "aid": a_id})
    
    return m1_id, m2_id


def _parse_json_block(text: str) -> Optional[Dict[str, Any]]:
    """Parse JSON object from LLM response, handling markdown blocks or wrapped text."""
    if not text:
        return None
    text = text.strip()
    try:
        return json.loads(text)
    except Exception:
        pass
    # Try markdown code block ```json ... ```
    m = re.search(r"```(?:json)?\s*(\{.*?\})\s*```", text, re.DOTALL)
    if m:
        try:
            return json.loads(m.group(1))
        except Exception:
            pass
    # Try greedy first { to last }
    m = re.search(r"(\{.*\})", text, re.DOTALL)
    if m:
        try:
            return json.loads(m.group(1))
        except Exception:
            pass
    return None


def _complete(client, system: str, user: str) -> Optional[Dict[str, Any]]:
    response = client.chat.completions.create(
        model="default",
        messages=[
            {"role": "system", "content": system},
            {"role": "user", "content": user},
        ],
        response_format={"type": "json_object"},
        temperature=0.75,
        max_tokens=1600,
        timeout=120.0,
        extra_body={"thinking_budget_tokens": 0},
    )
    return _parse_json_block(response.choices[0].message.content or "")


_YEAR_RE = re.compile(r"\b(\d{4})\b")


def years_out_of_window(text, first, last):
    """Every four-digit year in `text` that falls outside [first, last].

    THE GUARD BEHIND THE PROSE. _year_window_block states the window in plain
    numbers, which is the fix; this is the check that it was obeyed, because
    this codebase has learned repeatedly that a prose rule the model can shrug
    off needs a mechanical partner. Reports, never rewrites — a wrong year is
    worth knowing about, and silently rewriting one would put a year into a
    sentence whose meaning depends on it.
    """
    if not text or first is None:
        return []
    return sorted({int(y) for y in _YEAR_RE.findall(str(text))
                   if not (first <= int(y) <= last)})


def check_pair_years(data, rem, oth, this_year):
    """Audit one generated pair's years. Returns a list of complaint strings."""
    first, last = _pair_year_window(rem, oth, this_year)
    if first is None:
        return []
    out = []
    for field in ("shared_history", "person_a_perspective", "person_b_perspective",
                  "summary_a_to_b", "summary_b_to_a"):
        bad = years_out_of_window(data.get(field), first, last)
        if bad:
            out.append(f"{field}: {bad} outside {first}-{last}")
    moments = data.get("defining_moments")
    if isinstance(moments, str):
        moments = [moments]
    for m in (moments or []):
        bad = years_out_of_window(m, first, last)
        if bad:
            out.append(f"moment {m!r}: {bad} outside {first}-{last}")
    return out


def generate_pair(client, payload: Dict[str, Any], reason: str = "") -> Dict[str, Any]:
    """The two calls for one pair, merged into the shape write_edge_memories
    takes. Raises on a failed call; the harness and the forge both use it."""
    s1 = _complete(client, payload["system_prompt"], payload["user_prompt"])
    if not s1 or not s1.get("perspective"):
        raise RuntimeError("stage 1 returned no perspective")
    a_card, b_card = payload["person_a"], payload["person_b"]
    if payload.get("one_sided"):
        # The child remembers nothing: no stage 2, no second telling.
        data = {
            "relationship_tone": s1.get("relationship_tone"),
            "defining_moments": s1.get("defining_moments"),
            "shared_history": s1.get("shared_history"),
            "person_a_perspective": _as_text(s1.get("perspective")),
            "summary_a_to_b": _as_text(s1.get("verdict")),
            "person_b_perspective": "",
            "summary_b_to_a": "",
            "the_day": s1.get("the_day"),
            "one_sided": True,
        }
        try:
            _cy = (payload.get("game_date") or datetime.date(1066, 1, 1)).year
            _bad = check_pair_years(data, a_card, b_card, _cy)
            if _bad:
                print(f"[edge_memories] YEARS OUT OF WINDOW for "
                      f"{a_card.get('name')} & {b_card.get('name')}: {'; '.join(_bad)}")
        except Exception as _ye:
            print(f"[edge_memories] year audit skipped: {_ye}")
        return data
    user2 = build_stage2_prompt(a_card, b_card, payload["dynamics"], payload["locations"],
                                payload["a_kin"], s1, payload.get("game_date"))
    s2 = _complete(client, payload["stage2_system"], user2)
    if not s2 or not s2.get("perspective"):
        raise RuntimeError("stage 2 returned no perspective")
    data = {
        "relationship_tone": s1.get("relationship_tone"),
        "defining_moments": s1.get("defining_moments"),
        "shared_history": s1.get("shared_history"),
        # _as_text, NOT str(). THE BRACKET BUG WAS BORN ON THESE FOUR LINES:
        # str() on a list gives its REPR — "['I look at Kenneth…']" — and by the
        # time write_edge_memories saw the field it was already a plain string
        # with the brackets baked in, so a coercer down there could not tell it
        # from prose. Coerce at the door the model knocks on, not further in.
        "person_a_perspective": _as_text(s1.get("perspective")),
        "summary_a_to_b": _as_text(s1.get("verdict")),
        "person_b_perspective": _as_text(s2.get("perspective")),
        "summary_b_to_a": _as_text(s2.get("verdict")),
        "stage2_user_prompt": user2,
        # stage 1's one dated day (an invented day becomes a deed afterwards)
        "the_day": s1.get("the_day"),
    }
    # THE YEARS, AUDITED. _year_window_block counts the window for the model;
    # this says out loud when it ignored it anyway. Printed rather than fixed:
    # the year is load-bearing in the sentence around it, so a silent rewrite
    # would leave prose saying one thing and a date saying another. An ABSENT
    # complaint here is the evidence that the window landed.
    try:
        _cy = (payload.get("game_date") or datetime.date(1066, 1, 1)).year
        _bad = check_pair_years(data, a_card, b_card, _cy)
        if _bad:
            print(f"[edge_memories] YEARS OUT OF WINDOW for "
                  f"{a_card.get('name')} & {b_card.get('name')}: {'; '.join(_bad)}")
    except Exception as _ye:
        print(f"[edge_memories] year audit skipped: {_ye}")
    # The belt on the braces: a side that retells the OTHER's secret keeps
    # its verdict and loses its telling.
    #
    # SIDE B ONLY. Side a's call never carries b's secret in any form, so a
    # match there can only be coincidence — and it was: earth-13
    # (2026-09-05) dropped the count's telling of his sister (dealt eye:
    # her silences; her secret: unbelief in the nave) and of his chancellor
    # (drink at table; a heresy heard at market) on words like stone, heart,
    # winters and priest. Two of twelve pairs lost, nothing caught.
    #
    # Side b's prompt DOES carry a's secret, second-hand, whenever the
    # chronicler's account reconstructed it — that is the channel this guard
    # exists for. So the words b was legitimately given are the common
    # sections alone (their own card, a's exterior, kin, places); the
    # chronicler's account is evidence, not exemption. Subtracting the whole
    # stage-2 prompt, as before, subtracted the leak itself.
    sec = a_card.get("secret") or ""
    given_b = user2.split("\n### WHAT PASSED BETWEEN THEM")[0]
    if _secret_leak(data["person_b_perspective"], sec, given_b) or _secret_leak(data["summary_b_to_a"], sec, given_b):
        print(f"[edge_memories][leak] {reason}: side b retold {a_card['name']}'s secret; telling dropped")
        data["person_b_perspective"] = ""
        data["leak_dropped_side"] = "b"
    return data



def has_edge_memories(conn, a_id: str, b_id: str) -> bool:
    """Whether the pair already carry their shared history.

    RAISES rather than answering False on a broken query. This is the ONLY
    guard against regenerating every pair on a world that already has them —
    a swallowed Binder error would answer "no history" for the whole cast and
    silently double the forge's LLM bill. The callers in `add_pair` sit inside
    world-gen's own try/except, which is where a real failure belongs.
    """
    res = conn.execute(
        "MATCH (a:Character {id: $aid})-[:HAS_MEMORY]->(m:MemoryNode {memory_type: 'edge_history'})-[:ABOUT_CHARACTER]->(b:Character {id: $bid}) "
        "RETURN m.id ORDER BY m.id LIMIT 1",
        {"aid": a_id, "bid": b_id}
    )
    return res.has_next()


# Most little children (under NO_MEMORY_AGE) the player's turn-0 forge writes a
# one-sided memory for, over and above max_pairs.
_ONE_SIDED_CHILD_CAP = 6

# Shared histories between two NPCs, over and above the player's own pairs.
# Each pair is two LLM calls at the forge; eight is a bounded spend now that
# bonds exist only between souls who have met.
NPC_PAIR_BUDGET = 8


def select_turn0_pairs(conn, max_pairs: int = 18,
                       game_date: Optional[datetime.date] = None,
                       npc_pair_budget: int = NPC_PAIR_BUDGET) -> List[Tuple[str, str, str]]:
    """Select the high-salience character pairs for Turn 0 edge history generation.

    Returns a list of (a_id, b_id, reason) tuples, where a_id is typically the player.

    Every selector filters out LOD PLACEHOLDERS: a placeholder has no sheet, no
    traits and no secret, so a shared history written about one is written
    about nothing (and `fetch_characters` filters them out of the cast anyway).
    """
    game_date = game_date or datetime.date(1066, 1, 1)
    res = conn.execute("MATCH (c:Character) WHERE 'Player' IN c.roles RETURN c.id, c.name ORDER BY c.id LIMIT 1")
    if not res.has_next():
        return []
    row = res.get_next()
    pid, pname = row[0], row[1]

    pairs = []
    seen = set()

    def add_pair(a: str, b: str, reason: str):
        if a == b or not a or not b:
            return
        key = (min(a, b), max(a, b))
        if key in seen:
            return
        seen.add(key)
        # Put player as first element if involved
        pair = (pid, b if a == pid else a) if (a == pid or b == pid) else (a, b)
        if not has_edge_memories(conn, pair[0], pair[1]):
            pairs.append((pair[0], pair[1], reason))

    # 1. Spouse
    sp_res = conn.execute("MATCH (p:Character {id: $pid})-[:MARRIED_TO]-(s:Character) WHERE coalesce(s.is_dead, false) = false AND coalesce(s.is_placeholder, false) = false RETURN s.id, s.name ORDER BY s.id", {"pid": pid})
    while sp_res.has_next():
        r = sp_res.get_next()
        add_pair(pid, r[0], f"Spouse ({r[1]})")

    # 1b. Consorts who are NOT wives — the concubines.
    #
    # THE GAP THIS CLOSES: every category here reads a kin or office edge, and a
    # concubine has neither. Extra WIVES ride MARRIED_TO and were always caught
    # by step 1; CONCUBINE_OF is its own table (schema.py:149) and nothing in
    # this selector had ever heard of it. So the woman who shares the lord's bed
    # shared no history with him — her intro slide had no "WHAT YOU RECALL OF
    # THEM" at all unless she happened to trip the |opinion| >= 50 catch-all at
    # step 8, and a merely "Cool" regard does not (Idonea Ford, fenwickwold,
    # 2026-09-07). The consort step of the wizard added a cardinality the
    # readers were never grepped for; this is one of the readers.
    conc_res = conn.execute(
        "MATCH (k:Character)-[:CONCUBINE_OF]->(p:Character {id: $pid}) "
        "WHERE coalesce(k.is_dead, false) = false "
        "AND coalesce(k.is_placeholder, false) = false "
        "RETURN k.id, k.name ORDER BY k.id", {"pid": pid})
    while conc_res.has_next():
        r = conc_res.get_next()
        add_pair(pid, r[0], f"Concubine ({r[1]})")

    # 2. Parents
    par_res = conn.execute("MATCH (p:Character {id: $pid})-[:IS_CHILD_OF]->(par:Character) WHERE coalesce(par.is_dead, false) = false AND coalesce(par.is_placeholder, false) = false RETURN par.id, par.name ORDER BY par.id", {"pid": pid})
    while par_res.has_next():
        r = par_res.get_next()
        add_pair(pid, r[0], f"Parent ({r[1]})")

    # 3. Siblings
    sib_res = conn.execute("MATCH (p:Character {id: $pid})-[:IS_CHILD_OF]->(par:Character)<-[:IS_CHILD_OF]-(s:Character) WHERE s.id <> $pid AND coalesce(s.is_dead, false) = false AND coalesce(s.is_placeholder, false) = false RETURN DISTINCT s.id, s.name ORDER BY s.id", {"pid": pid})
    while sib_res.has_next():
        r = sib_res.get_next()
        add_pair(pid, r[0], f"Sibling ({r[1]})")

    # 4. Children old enough to remember. db.ages.NO_MEMORY_AGE is the ONE
    #    line for that (a child of three has a nature and no memory), and the
    #    age is the month/day-adjusted one build_full_character_card computes —
    #    a bare year subtraction made a four-year-old of a soul born in
    #    December, and gave her a decade of shared history.
    from db.ages import NO_MEMORY_AGE
    little = []
    ch_res = conn.execute("MATCH (c:Character)-[:IS_CHILD_OF]->(p:Character {id: $pid}) WHERE coalesce(c.is_dead, false) = false AND coalesce(c.is_placeholder, false) = false RETURN c.id, c.name, c.dob ORDER BY c.dob, c.id", {"pid": pid})
    while ch_res.has_next():
        r = ch_res.get_next()
        dob = r[2]
        if isinstance(dob, datetime.datetime):
            dob = dob.date()
        if dob:
            age = (game_date.year - dob.year
                   - ((game_date.month, game_date.day) < (dob.month, dob.day)))
        else:
            age = 20
        if age >= NO_MEMORY_AGE:
            add_pair(pid, r[0], f"Child ({r[1]}, age {age})")
        else:
            # ONE-SIDED (user 2026-11-03): the child remembers nothing, the
            # parent remembers the child. Held apart and appended AFTER the
            # player's other pairs, so no existing pair's deal or order moves.
            little.append((r[0], f"Child ({r[1]}, age {age}; remembered by the parent, remembers nothing)"))

    # 5. Council members
    coun_res = conn.execute("MATCH (c:Character) WHERE c.council_of = $pid AND coalesce(c.is_dead, false) = false AND coalesce(c.is_placeholder, false) = false RETURN c.id, c.name, c.roles ORDER BY c.id", {"pid": pid})
    while coun_res.has_next():
        r = coun_res.get_next()
        role_str = [x for x in (r[2] or []) if x in ("Marshal", "Spymaster", "Steward", "Chancellor", "Court Chaplain", "Court Physician")]
        title = ", ".join(role_str) if role_str else "Council"
        add_pair(pid, r[0], f"Council ({r[1]} - {title})")

    # 6. Page / Handmaid
    try:
        from db.household_generator import page_of
        pg_id = page_of(conn, pid)
        if pg_id:
            pg_res = conn.execute("MATCH (c:Character {id: $id}) WHERE coalesce(c.is_placeholder, false) = false RETURN c.name", {"id": pg_id})
            if pg_res.has_next():
                add_pair(pid, pg_id, f"Page ({pg_res.get_next()[0]})")
    except Exception as e:
        print(f"[edge_memories] Page lookup skipped: {e}")

    # 7. Lovers, Rivals, Friends with player
    for rel_type, label in [("IS_LOVER", "Lover"), ("IS_RIVAL", "Rival"), ("IS_FRIEND", "Friend")]:
        rel_res = conn.execute(f"MATCH (p:Character {{id: $pid}})-[:{rel_type}]-(c:Character) WHERE coalesce(c.is_dead, false) = false AND coalesce(c.is_placeholder, false) = false RETURN c.id, c.name ORDER BY c.id", {"pid": pid})
        while rel_res.has_next():
            r = rel_res.get_next()
            add_pair(pid, r[0], f"{label} ({r[1]})")

    # 8. Extreme opinions with player (|opinion| >= 50)
    op_res = conn.execute("MATCH (c:Character)-[r:OPINION_OF]->(p:Character {id: $pid}) WHERE abs(r.score) >= 50 AND coalesce(c.is_dead, false) = false AND coalesce(c.is_placeholder, false) = false RETURN c.id, c.name, r.score ORDER BY abs(r.score) DESC, c.id LIMIT 6", {"pid": pid})
    while op_res.has_next():
        r = op_res.get_next()
        add_pair(pid, r[0], f"High Regard ({r[1]}, score={r[2]})")

    player_pairs = pairs[:max_pairs]
    for cid_, reason_ in little[:_ONE_SIDED_CHILD_CAP]:
        key_ = (min(pid, cid_), max(pid, cid_))
        if key_ in seen:
            continue
        seen.add(key_)
        if not has_edge_memories(conn, pid, cid_):
            player_pairs.append((pid, cid_, reason_))

    # 9. BONDS BETWEEN TWO NPCs, on their own budget. This used to take only
    #    council-to-council rivals and affairs, and only in the player's
    #    leftover slots — so a sister's rival (Basilia and Osgyth, Earth 12)
    #    had a bond edge the dialogue reads and no history behind it. A bond
    #    both souls carry is worth a shared history whoever they are; the
    #    gate is that BOTH have a sheet (placeholders have nothing to
    #    remember with). Since bonds are now written only between souls who
    #    have met, the count stays small. Lovers first, then rivals, then
    #    friends; deterministic order so a re-forge selects the same pairs.
    npc_pairs = []
    npc_seen = set()

    # 9a. THE HOUSEHOLD'S OWN POLITICS — CONSORT TO CONSORT, ahead of the bonds.
    #
    # Two women who share one husband have a history whether or not the bond
    # dice ever linked them, and it is the most legible history in the house:
    # the lord can look at his wives and read whether they keep each other's
    # counsel or each other's grudges. Nothing generated it before — co-consorts
    # matched no category here, so a polygamous household was a set of women who
    # had never met on the page.
    #
    # Taken FIRST out of the NPC budget, and capped at 6 pairs: consorts grow
    # quadratically (five of them is ten pairs) and would otherwise crowd out
    # every affair and rivalry in the realm. Deterministic order, so a re-forge
    # picks the same ones.
    consorts, c_seen = [], set()
    for _q, _kind in (
        ("MATCH (p:Character {id: $pid})-[:MARRIED_TO]-(c:Character) "
         "WHERE coalesce(c.is_dead, false) = false "
         "AND coalesce(c.is_placeholder, false) = false "
         "RETURN c.id, c.name ORDER BY c.id", "wife"),
        ("MATCH (c:Character)-[:CONCUBINE_OF]->(p:Character {id: $pid}) "
         "WHERE coalesce(c.is_dead, false) = false "
         "AND coalesce(c.is_placeholder, false) = false "
         "RETURN c.id, c.name ORDER BY c.id", "concubine"),
    ):
        try:
            _res = conn.execute(_q, {"pid": pid})
        except Exception as e:
            print(f"[edge_memories] consort lookup ({_kind}) skipped: {e}")
            continue
        while _res.has_next():
            _cid, _cname = _res.get_next()
            if _cid not in c_seen:
                c_seen.add(_cid)
                consorts.append((_cid, _cname, _kind))
    for _i in range(len(consorts)):
        for _j in range(_i + 1, len(consorts)):
            if len(npc_pairs) >= min(6, npc_pair_budget):
                break
            a_id, a_name, a_kind = consorts[_i]
            b_id, b_name, b_kind = consorts[_j]
            key = (min(a_id, b_id), max(a_id, b_id))
            if key in npc_seen or key in seen:
                continue
            npc_seen.add(key)
            if not has_edge_memories(conn, a_id, b_id):
                npc_pairs.append((key[0], key[1],
                                  f"Co-consort ({a_name} the {a_kind} & "
                                  f"{b_name} the {b_kind}) — they share a husband"))

    for rel_type, label in [("IS_LOVER", "Affair"), ("IS_RIVAL", "Rivalry"), ("IS_FRIEND", "Friendship")]:
        if len(npc_pairs) >= npc_pair_budget:
            break
        try:
            rel_res = conn.execute(
                f"MATCH (a:Character)-[:{rel_type}]-(b:Character) "
                f"WHERE a.id < b.id AND a.id <> $pid AND b.id <> $pid "
                f"AND coalesce(a.is_dead, false) = false AND coalesce(b.is_dead, false) = false "
                f"AND coalesce(a.is_placeholder, false) = false AND coalesce(b.is_placeholder, false) = false "
                f"RETURN a.id, b.id, a.name, b.name ORDER BY a.id, b.id", {"pid": pid})
        except Exception as e:
            print(f"[edge_memories] {rel_type} NPC pair lookup skipped: {e}")
            continue
        while rel_res.has_next() and len(npc_pairs) < npc_pair_budget:
            r = rel_res.get_next()
            key = (r[0], r[1])
            if key in npc_seen or key in seen:
                continue
            npc_seen.add(key)
            if not has_edge_memories(conn, r[0], r[1]):
                npc_pairs.append((r[0], r[1], f"{label} ({r[2]} & {r[3]})"))

    return player_pairs + npc_pairs


# ==============================================================================
# AN INVENTED DAY BECOMES A DEED (recollection warmth D2, 2026-10-20)
#
# When THE DAY was dealt from a table (not found in the record), stage 1 says
# which year it fell in and who did it (the_day). Once the pair's memories are
# written, that day is minted as a private deed so it reads back in the Deeds
# window and the record with the right teacher, nurse or helper. Only the
# table keys that map to a kind mint anything; the rest stay a memory.
# ==============================================================================

_DAY_DEED_KIND = {
    # DAY_KINDS
    "day:help": "help_given", "day:mend": "quarrel_mended", "day:journey": "journey_together",
    "day:sick": "nursed", "day:gift": "favour", "day:lesson": "lesson",
    "day:secret": "kept_secret", "day:promise": "kept_secret",
    # COLD_DAY_KINDS
    "cold:word": "slight", "cold:place": "slight",
    # CHILD_TURNINGS
    "child:bully": "help_given", "child:blame": "help_given", "child:lie": "kept_secret",
    "child:den": "kept_secret", "child:fever": "nursed", "child:gift": "favour",
    # CARETAKER_TURNINGS
    "care:fever": "nursed", "care:lesson": "lesson", "care:letters": "lesson",
    "care:fall": "help_given", "care:cover": "kept_secret",
}
_DAY_WHAT_WORDS = 12


def _norm_name(x) -> str:
    return " ".join(re.sub(r"[^\w\s'-]", " ", str(x or "")).lower().split())


def _who_acted(who, a_card, b_card) -> Optional[str]:
    """Which of the two the model named (case-insensitive; a style or a bare
    first name is tolerated), or None when neither or when it is ambiguous."""
    n = set(_name_tokens(_norm_name(who)))
    if not n:
        return None
    hits = []
    for card in (a_card, b_card):
        try:
            full = set(_name_tokens(card.get("name")))
        except Exception:
            continue
        if full and n <= full:
            hits.append(card["id"])
    return hits[0] if len(hits) == 1 else None


def _clean_what(what, *cards) -> str:
    """The deed's few words: no doer's name, no comma, <= 12 words; '' if bad."""
    t = str(what or "").replace(",", " ").strip()
    if not t:
        return ""
    names = [str(c.get("name") or "").strip() for c in cards]
    # whole names first, then the parts a model shortens them to
    for cand in sorted({n for n in names if n}, key=len, reverse=True):
        t = re.sub(r"\b" + re.escape(cand) + r"(?:'s)?\b", " ", t, flags=re.I)
    for cand in sorted({w for n in names for w in n.split() if len(w) > 2
                        and w.lower() not in ("the", "and", "lady", "lord", "duchess", "duke")},
                       key=len, reverse=True):
        t = re.sub(r"\b" + re.escape(cand) + r"(?:'s)?\b", " ", t, flags=re.I)
    # a connective left hanging at either end once a name has gone
    t = " ".join(t.split())
    t = re.sub(r"^(?:(?:of|from|by|to|with|and|for)\s+)+", "", t, flags=re.I)
    t = re.sub(r"(?:\s+(?:of|from|by|to|with|and|for))+$", "", t, flags=re.I)
    t = " ".join(t.split()).strip(" .;:-")
    if not t or len(t.split()) > _DAY_WHAT_WORDS:
        return ""
    return t


def mint_day_deed(conn, a_card, b_card, dynamics, the_day,
                  game_date: Optional[datetime.date] = None) -> Optional[str]:
    """Mint the invented day of one pair as a private deed (origin 'annals',
    both INVOLVED_IN, both KNOWS_DEED via 'did', no regard reaction), through
    the Annals' own writer. Returns the deed id, or None (one log line says
    why) when anything fails to validate. Idempotent: the id is stable on
    (pair, kind), so a second call adds nothing. Call OUTSIDE any open
    transaction. Never raises."""
    try:
        key = (dynamics or {}).get("day_kind")
        kind = _DAY_DEED_KIND.get(key or "")
        if not kind:
            return None
        a_id, b_id = a_card["id"], b_card["id"]
        tag = f"{a_card.get('name')} & {b_card.get('name')}"

        def _no(why):
            print(f"[edge_memory] day deed not minted for {tag} ({key}): {why}")
            return None

        if not isinstance(the_day, dict):
            return _no("stage 1 gave no the_day")
        this_year = (game_date or datetime.date(1066, 1, 1)).year
        first, last = _pair_year_window(a_card, b_card, this_year)
        raw_year = the_day.get("year")
        if isinstance(raw_year, bool):
            return _no("year not a number")
        try:
            year = int(str(raw_year).strip())
        except (TypeError, ValueError):
            return _no(f"year {raw_year!r} not a number")
        # the world begins on 1 Jan of this_year: a deed of that year would be in the future
        if first is None or year < first or year >= this_year:
            return _no(f"year {year} outside {first}-{this_year - 1}")
        actor = _who_acted(the_day.get("who_acted"), a_card, b_card)
        if actor is None:
            return _no(f"who_acted {the_day.get('who_acted')!r} is neither of the two")
        other = b_id if actor == a_id else a_id
        what = _clean_what(the_day.get("what"), a_card, b_card)
        if not what:
            return _no(f"what {the_day.get('what')!r} empty or over {_DAY_WHAT_WORDS} words")
        from db import annals, deed_batch, deed_catalog, deeds
        did = annals.deed_id(kind, "forge_day", *sorted((a_id, b_id)))
        minute = deeds.gen_deed_minute(did, year)
        sp = deed_catalog.CATALOG[kind]
        d = {"id": did, "kind": kind, "minute": minute, "end_minute": 0,
             "since_year": year, "ongoing": False, "place_id": "", "fort_id": "",
             "county_id": "", "facts": [f"what:{what}"], "origin": annals.ORIGIN,
             "text": "", "severity": int(sp.severity or 0), "part_of": "",
             "crime_key": "", "parties": [(actor, sp.roles[0]), (other, sp.roles[1])],
             "knowers": [(actor, "did", minute), (other, "did", minute)]}
        deed_batch.write(conn, [d])
        return did
    except Exception as e:
        print(f"[edge_memory] day deed skipped: {e}")
        return None


def generate_turn0_edge_memories(
    conn,
    client,
    game_date: Optional[datetime.date] = None,
    progress=None,
    max_pairs: int = 18,
    # ONE WORKER PER LLAMA SLOT. Both launchers give the dialogue server two
    # (-np 2: main.py:853 via LLAMA_SLOTS, db/population_engine.py:106); more
    # threads than slots only queues the calls behind each other.
    max_workers: int = 2
) -> int:
    """Generate and persist Turn 0 bidirectional edge memories during world-gen.
    
    Pairs selected:
    - Player's spouse and concubines, living parents, siblings, and children
      old enough to remember (db.ages.NO_MEMORY_AGE)
    - Player's council members and personal page/handmaid
    - Player's lovers, rivals, close friends, and extreme-regard courtiers
    - CO-CONSORTS with each other (wives and concubines share a husband and so
      share a history), capped at 6 pairs
    - Intra-court high drama pairs if slots remain
    """
    if client is None:
        return 0
        
    t0 = time.time()
    ensure_memory_node_narrative_column(conn)
    
    pairs = select_turn0_pairs(conn, max_pairs=max_pairs, game_date=game_date)
    if not pairs:
        print("[edge_memories] No eligible pairs found for generation.")
        return 0
        
    print(f"[edge_memories] Compiling payloads for {len(pairs)} turn 0 pairs...")
    
    # 1. Compile payloads sequentially using conn
    compiled_tasks = []
    # ONE DEALER for the run: the days, lenses, turns and shapes are spread over
    # a rememberer's pairs, which only works because this loop is SEQUENTIAL.
    dealer: Dict[str, Any] = {}
    for a_id, b_id, reason in pairs:
        try:
            payload = build_pair_payload(conn, a_id, b_id, game_date=game_date, dealer=dealer)
            if payload:
                compiled_tasks.append((a_id, b_id, reason, payload))
        except Exception as e:
            print(f"[edge_memories] Failed to compile payload for {reason}: {e}")
            
    if not compiled_tasks:
        return 0

    print(f"[edge_memories] Generating {len(compiled_tasks)} shared histories in two calls each...")

    def _call_llm(task):
        a_id, b_id, reason, payload = task
        try:
            return (a_id, b_id, reason, generate_pair(client, payload, reason), None)
        except Exception as exc:
            return (a_id, b_id, reason, None, exc)

    # 2. Run LLM calls concurrently
    results = []
    total = len(compiled_tasks)
    completed_count = 0
    
    with ThreadPoolExecutor(max_workers=max(1, max_workers)) as ex:
        future_to_task = {ex.submit(_call_llm, t): t for t in compiled_tasks}
        for fut in as_completed(future_to_task):
            res = fut.result()
            results.append(res)
            completed_count += 1
            if progress:
                # ProgressReporter.report takes int(pct) and clamps monotonic,
                # so a 62.0->62.9 sub-range never moved the bar at all. This
                # lane owns the whole integer band 62..64 and its own stage
                # key — "memories" is already spoken for (population_engine
                # reports it at 39).
                progress.report("histories",
                                62 + int(2 * completed_count / total),
                                f"Weaving shared history ({completed_count}/{total})")

    # 3. Persist results sequentially to Kuzu using conn
    saved_count = 0
    by_pair = {(t[0], t[1]): t[3] for t in compiled_tasks}
    for a_id, b_id, reason, data, exc in results:
        if exc or not data:
            print(f"[edge_memories] Skipping {reason} due to LLM error: {exc}")
            continue
        try:
            write_edge_memories(conn, a_id, b_id, data, game_date=game_date)
            saved_count += 1
        except Exception as w_exc:
            print(f"[edge_memories] Failed to write memories for {reason}: {w_exc}")
            continue
        # The memory is written; an invented day now becomes a deed (its own
        # fenced write, outside the memory writes: a failure keeps the memory).
        try:
            pl = by_pair.get((a_id, b_id))
            if pl and (pl.get("dynamics") or {}).get("day_kind"):
                mint_day_deed(conn, pl["person_a"], pl["person_b"], pl["dynamics"],
                              data.get("the_day"), game_date=game_date)
        except Exception as m_exc:
            print(f"[edge_memories] day deed skipped for {reason}: {m_exc}")

    elapsed = time.time() - t0
    print(f"[edge_memories] Stamped {saved_count}/{total} shared history pairs in {elapsed:.1f}s")
    return saved_count
