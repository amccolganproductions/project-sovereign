"""Dedicated per-soul memory writer — the isolated call the batch could not be.

Why this module exists (measured, 2026-08-31): memories used to be one field
among eight in the shared enrichment completion, and no wording could fix what
that architecture caused. The improved in-batch prompt plateaued at ~11-15%
deed-drift/spectator defects; the SAME model on the SAME souls, asked for
memories in an isolated per-soul call, benched 0/24. Call isolation was the one
structural difference. So memories are written here, alone: one soul, one call,
one sampler tuned for prose, a payload that carries only what a memory is made
of.

What the payload adds over the old batch profile:
  * REAL GROUND. The soul's actual home and the named places around it, so the
    dealt place of a memory can be somewhere that exists in the world instead
    of a generic yard. (Dealt facts are obeyed where batch-wide rules are
    shrugged off — this module deals the concrete thing per soul throughout.)
  * THE SOUL SHEET, when it exists. Likes, dislikes and the old wound (written
    lazily by db/soul.py) give a memory something personal to have earned.
    This module never triggers ensure_soul itself — it reads what is there.
  * GENDER AND A DEALT PRONOUN for every party (the misgendering root cause
    was a payload hole, not the prompt).

Everything dealt is dealt WITHOUT REPLACEMENT and seeded on stable ids, so a
regenerated world tells the same story (gen_style.deal_distinct's law).

The beats contract is shared with llm_util. Since Long Memories 2.0
(2026-09-05) the model returns ONE happening written twice per memory:
`the_deed`, one sentence, which compose_memory_beats lifts into
`subjective_summary` — the line every prompt in the game reads — and
`perspective`, five sentences, which it lifts into `narrative`, stored beside
it and read only by the dossier and the intro slide. The old
their_deed/outcome/verdict triple is still accepted and still joined into the
summary, for saved worlds and for a model that answers in the old shape; such
a memory simply has no narrative. Composition runs BEFORE clean_memory_shapes
and guard_memories — that order is load-bearing (an unlifted memory would be
replaced by a canned string and lost, and the faith guard reads the prose).
"""
import datetime
import json
import random
import re
from types import SimpleNamespace

from db.gen_style import (AUTHENTIC_PROSE,
                          MATURE_CONTENT, MEMORY_PARTICULARS,
                          MEMORY_EYES, MEMORY_OBJECTS, MEMORY_PLACES,
                          deal_distinct)
from db.masked_presence import station_role
from db import secret_store as _secrets
from llm_util import chat_json, clean_memory_shapes, compose_memory_beats

# How many memories one call asks for: the soul's OWN, and nothing else.
#
# THE CLEAN CUT (2026-09-03): world-gen and the intro no longer pre-seed edge
# memories, the lord's memory of a soul, or a BOND_STANDING. Only a soul's own
# long_term_memories are written here. Every IN-PLAY memory writer (idle_engine,
# death_narrative, the post-dialogue summariser, council votes) is untouched.
SELF_MEMORIES = 2

# Under this age a soul REMEMBERS nothing (memory_when_of already refuses a
# day): no own memories at all, and since the clean cut no call is made for
# one either. Earth-7 wrote a newborn's own memory of spitting milk on the
# nurse. Lives in db/ages with the other lines
# the mechanics turn on; deliberately ABOVE ages.INFANT_AGE (a child of
# three has a nature and no memory).
# Imported under BOTH names on purpose: `_INFANT_AGE` is what the existing
# call sites read, and the alias is a misnomer this module has carried for
# a while (it is the no-memory line, five, not ages.INFANT_AGE, two).
from db.ages import NO_MEMORY_AGE, ADULT_AGE, ROMANCE_MIN
_INFANT_AGE = NO_MEMORY_AGE


def _rows(conn, query, params=None):
    res = conn.execute(query, params or {})
    out = []
    while res.has_next():
        out.append(res.get_next())
    return out


def _one(conn, query, params=None):
    got = _rows(conn, query, params)
    return got[0] if got else None


def _age_on(dob, when):
    if not dob or not when:
        return None
    if isinstance(dob, datetime.datetime):
        dob = dob.date()
    if isinstance(when, datetime.datetime):
        when = when.date()
    try:
        return when.year - dob.year - ((when.month, when.day) < (dob.month, dob.day))
    except Exception:
        return None


def _pronouns(gender):
    fem = bool(gender and str(gender).upper().startswith("F"))
    return {
        "gender": gender or ("Female" if fem else "Male"),
        "pronoun": "she" if fem else "he",
        "pronoun_object": "her" if fem else "him",
        "pronoun_possessive": "her" if fem else "his",
    }


def _game_date(conn, given=None):
    if given:
        return given.date() if isinstance(given, datetime.datetime) else given
    row = _one(conn, "MATCH (g:GameState) RETURN g.current_date")
    if row and row[0]:
        d = row[0]
        return d.date() if isinstance(d, datetime.datetime) else d
    return datetime.date(1066, 1, 1)


_CHAR_KEYS = ("name", "gender", "dob", "roles", "visible_traits",
              "hidden_traits", "values", "soul", "religion_id",
              "secret_religion_id", "is_noble", "secret", "goals")


def _faith_of(conn, cid):
    """(religion_id, secret_religion_id) — from the FOLLOWS_RELIGION /
    SECRETLY_FOLLOWS edges, which is where a soul's faith actually lives.
    `c.religion_id` was never a Character column on any forged world, so
    the read below threw on EVERY soul and the all-or-nothing fallback
    dropped nobility, sheet, secret and goals from every memory payload
    since this module was written (found on earth-6, 2026-09-02)."""
    try:
        from db import religion as _rel
        rid, _name = _rel.religion_of(conn, cid)
        return rid, _rel.secret_religion_of(conn, cid)
    except Exception:
        return None, None


def _char_row(conn, cid):
    try:
        row = _one(conn, """
            MATCH (c:Character {id: $cid})
            RETURN c.name, c.gender, c.dob, c.roles, c.visible_traits,
                   c.hidden_traits, c.values, c.soul,
                   coalesce(c.is_noble, false), c.goals
            """, {"cid": cid})
        if not row:
            return None
        keys = [k for k in _CHAR_KEYS
                if k not in ("religion_id", "secret_religion_id", "secret")]
        out = dict(zip(keys, row))
        out["religion_id"], out["secret_religion_id"] = _faith_of(conn, cid)
        out["secret"] = _secrets.read(conn, cid)   # Deeds (db/deeds.py)
        return out
    except RuntimeError:
        # religion_id, soul and friends are LAZY columns added by the boot
        # migrations — a never-migrated world (mid-forge) lacks them, and the
        # Binder error would otherwise fail the whole soul. Fall back to the
        # core row; everything optional reads as absent.
        row = _one(conn, """
            MATCH (c:Character {id: $cid})
            RETURN c.name, c.gender, c.dob, c.roles, c.visible_traits
            """, {"cid": cid})
        if not row:
            return None
        out = dict.fromkeys(_CHAR_KEYS)
        out.update(dict(zip(_CHAR_KEYS[:5], row)))
        # ONE missing column must not cost the rest: the old all-or-nothing
        # fallback threw away is_noble, the soul sheet, the secret and the
        # goals together, so every noble read as a commoner and no memory
        # saw a single like. Each lazy column is asked for on its own.
        for key, expr in (("hidden_traits", "c.hidden_traits"),
                          ("values", "c.values"), ("soul", "c.soul"),
                          ("is_noble", "coalesce(c.is_noble, false)"),
                          ("goals", "c.goals")):
            try:
                r = _one(conn, f"MATCH (c:Character {{id: $cid}}) RETURN {expr}",
                         {"cid": cid})
                if r:
                    out[key] = r[0]
            except RuntimeError:
                pass
        out["religion_id"], out["secret_religion_id"] = _faith_of(conn, cid)
        out["secret"] = _secrets.read(conn, cid)   # Deeds (db/deeds.py)
        return out


def _house_fallback(row, fallback="commoner"):
    if row and row.get("is_noble"):
        name = (row.get("name") or "").strip()
        fem = bool(str(row.get("gender") or "").upper().startswith("F"))
        title = "a lady" if fem else "a lord"
        if " of " in name:
            house = f"the house of {name.rsplit(' of ', 1)[-1].strip()}"
        else:
            house = "the house"
        return f"{title} of {house}"
    return fallback


def _station_of(row, fallback="commoner"):
    if not row:
        return fallback
    return station_role(row.get("roles"),
                        fallback=_house_fallback(row, fallback=fallback))


# --- The real ground of a soul's life --------------------------------------

def _places_of(conn, cid):
    """The NAMED places this soul's memories may stand on: their roof, the
    settlement over it, and a few structures within that settlement.

    Interiors are lazy and a thin soul may have no anchor at all — every
    query here tolerates emptiness and the caller falls back to the generic
    dealt places. Never mints anything (the anchor backstop is the
    enrichment path's business, not the memory writer's)."""
    home = None
    grounds = []
    anchor = _one(conn, """
        MATCH (c:Character {id: $cid})-[:LOCATED_IN]->(s:LocationNode)
        RETURN s.id, s.name, s.type""", {"cid": cid})
    if not anchor:
        return home, grounds
    aid, aname, _atype = anchor
    if aname:
        home = aname
    # Walk CONTAINS upward at most twice: room -> structure -> settlement.
    top_id, top_name = aid, aname
    for _ in range(2):
        parent = _one(conn, """
            MATCH (p:LocationNode)-[:CONTAINS]->(l:LocationNode {id: $lid})
            RETURN p.id, p.name""", {"lid": top_id})
        if not parent:
            break
        top_id, pname = parent[0], parent[1]
        if pname:
            top_name = pname
            grounds.append(pname)
    # Named structures under the top container (the settlement), and named
    # rooms under the anchor itself when its interior already exists.
    for lid, cap in ((top_id, 4), (aid, 3)):
        for r in _rows(conn, """
            MATCH (s:LocationNode {id: $sid})-[:CONTAINS]->(b:LocationNode)
            WHERE NOT b.type IN ['AssetPoint', 'Window']
            RETURN b.name ORDER BY b.id LIMIT $cap""", {"sid": lid, "cap": cap}):
            if r[0] and r[0] not in grounds and r[0] != home:
                grounds.append(r[0])
    return home, grounds


def _deal_places(real_places, seed, count):
    """Deal memory places, preferring the soul's REAL named ground.

    The generic MEMORY_PLACES table exists so no shared scenic example can
    collapse forty souls onto one riverbank; a real place name is better
    still — it is dealt, concrete, and unique to this soul's geography. The
    generic table tops up when the real ground is thin, keeping the deal
    without replacement across the union."""
    table = {}
    for i, name in enumerate(sorted(p for p in real_places if p)):
        table[f"real_{i:02d}"] = name
    if len(table) < count + 1:
        table.update(MEMORY_PLACES)
    return deal_distinct(table, seed, count)


def deal_memory_slots(cid, dob, real_places, count, *, salt=""):
    """The dealt facts behind `count` own memories, one dict each:
    {"when": {years_ago, season, you_were}, "place", "turns_on", "eye"}, and
    the calendar date behind each `when` in a parallel list.

    ONE DEALER FOR BOTH DOORS. The lazy call (build_memory_payload) always
    dealt these; the whole-soul call at the forge dealt NOTHING -- its profile
    carried a comment saying memory_gen deals its own, and memory_gen was
    never asked. So every forged soul's memories were written from the prose
    rules alone, which is a large part of why they read alike. Both doors now
    call this. A memory whose `when` cannot be dealt (a soul under the
    no-memory age) is dropped from the list rather than dealt undated."""
    from db import population_engine as _pe
    places = _deal_places(real_places, f"place:{cid}{salt}", count)
    objs = deal_distinct(MEMORY_OBJECTS, f"turnson:{cid}{salt}", count)
    eyes = deal_distinct(MEMORY_EYES, f"eye:{cid}{salt}", count)
    slots, dates = [], []
    for i in range(count):
        d, w = _pe.memory_when_solo(dob, salt=f"{cid}:{i}{salt}")
        if not w:
            continue
        slots.append({"when": w, "place": places[i], "turns_on": objs[i],
                      "eye": eyes[i]})
        dates.append(d)
    return slots, dates


# --- Payload ----------------------------------------------------------------

def build_memory_payload(conn, cid, *, game_date=None, rng_seed=None):
    """Everything ONE memory call needs, and nothing else.

    Returns (payload, dates) or (None, None). `dates` carries the dealt
    calendar date behind each memory's age-snapshot (the 'self' list), so
    the writer can store the very date the prose was built to — the
    dossier's 'years ago' then never disagrees with the memory's own
    telling. Deterministic per world state; `rng_seed` salts every deal
    for callers that need a fresh hand (regeneration).

    Since the clean cut this carries the soul's OWN fields only: no
    close_associates, no lord block."""
    subject = _char_row(conn, cid)
    if not subject:
        return None, None
    from db import population_engine as _pe
    game_date = _game_date(conn, game_date)
    salt = f"|{rng_seed}" if rng_seed is not None else ""
    age = _age_on(subject["dob"], game_date)

    infant = age is not None and age < _INFANT_AGE
    payload = {"id": cid, "name": subject["name"]}
    payload.update(_pronouns(subject["gender"]))
    if age is not None:
        payload["age"] = age
    if infant:
        payload["infant"] = True
    payload["role"] = _station_of(subject)
    payload["visible_traits"] = list(subject["visible_traits"] or [])
    if subject["values"]:
        payload["values"] = list(subject["values"])
    # The sheet's secret and goals anchor the OWN memories — the old batch
    # contract ("where a secret names a deed, one memory is the doing of it")
    # survives the split, or the enrichment-time corroboration seed that
    # _apply_enrichment used to write would be orphaned.
    _sec = _secrets.joined(subject.get("secret"))
    if _sec:
        payload["secret"] = _sec
    if subject.get("goals"):
        payload["goals"] = list(subject["goals"])

    # The soul sheet, when the lazy pass has already paid for it.
    sheet = {}
    if subject["soul"]:
        try:
            sheet = json.loads(subject["soul"]) or {}
        except (TypeError, ValueError):
            sheet = {}
    for key in ("likes", "dislikes"):
        if sheet.get(key):
            payload[key] = sheet[key]
    if sheet.get("wound"):
        payload["wound"] = sheet["wound"]
    # HOW THEY SPEAK, AND THEIR DEAD (recollection warmth, 2026-10-20). The
    # system prompt tells the model to use both when present; plain strings,
    # and a key is simply absent when there is nothing to say (never None).
    _voice = str(sheet.get("voice") or "").strip()
    if _voice:
        payload["voice"] = _voice
    try:
        from db.edge_memory_engine import their_dead_lines
        _dead = their_dead_lines(conn, cid, subject.get("roles"), game_date=game_date,
                                  born_year=(subject["dob"].year if subject.get("dob") else None))
        if _dead:
            payload["their_dead"] = "; ".join(_dead)
    except Exception as e:
        print(f"[memory_gen] their-dead skipped for {cid}: {e}")

    # THEIR KIN, AS THE WORLD HOLDS THEM (12-02: Duke Conan, childless, remembered
    # "the day my son was born" from a free slot). The writer is told every child
    # and spouse this soul has ever had, living or dead, or plainly that there is
    # none: an absent key read as licence to invent one.
    try:
        payload.update(_kin_of(conn, cid))
    except Exception as e:
        print(f"[memory_gen] kin skipped for {cid}: {e}")

    # The real ground.
    home, grounds = _places_of(conn, cid)
    if home:
        payload["home"] = home
    if grounds:
        payload["named_places"] = grounds
    real_places = ([home] if home else []) + grounds

    # The soul's own memories: dealt facts per memory, one entry each. A
    # babe in arms has none at all -- write_memories_for skips the call for
    # one outright. The birth year rides with the age: given ages alone the
    # model miscounts (three of three tellings on earth-13, 2026-09-05).
    n_self = 0 if infant else SELF_MEMORIES
    if subject["dob"]:
        payload["born"] = subject["dob"].year
    slots, dealt = deal_memory_slots(cid, subject["dob"], real_places, n_self,
                                     salt=salt)
    # FROM THE RECORD (Past as Deeds, 2026-10-19). The model used to be handed
    # an age, a season and a dealt object and asked to invent what happened —
    # and it invented weddings, sons and burials the world never held. Now the
    # soul's most memorable deeds (db/annals.deeds_for_memory: catalogue
    # salience x their part in it, faded logarithmically) are dealt FIRST: the
    # slot says what truly happened, when, and how old the soul was; the dealt
    # object and eye still give it its texture. Free slots fill the rest, as
    # before. `record` is the soul's own life record so no memory contradicts it.
    slots, dealt, deed_dates, record = deal_from_record(
        conn, cid, subject["dob"], game_date, slots, dealt)
    if record:
        payload["record"] = record
    if slots:
        payload["memories"] = slots
    dates = {"self": dealt, "deeds": deed_dates}

    return payload, dates


def _kin_of(conn, cid):
    """{'children': 'A, B' | 'none', 'spouse': 'C' | 'none'} -- every child and
    spouse the soul has ever had, living or dead, by name. Both keys are always
    present: 'none' is the fact the memory writer most needs."""
    def _names(q):
        # A kin table not yet in this schema (lazy rels, a probe's hand
        # schema) holds no kin: none, not a crash.
        try:
            res = conn.execute(q, {"cid": cid})
        except RuntimeError as exc:
            if "does not exist" in str(exc):
                return []
            raise
        out = []
        while res.has_next():
            n = res.get_next()[0]
            if n and n not in out:
                out.append(n)
        return out
    kids = _names("MATCH (c:Character {id: $cid})-[:IS_PARENT_OF]->(x:Character) "
                  "RETURN DISTINCT x.name ORDER BY x.name")
    # Both parent encodings (a224e97d): IS_PARENT_OF down, IS_CHILD_OF up.
    for n in _names("MATCH (x:Character)-[:IS_CHILD_OF]->(c:Character {id: $cid}) "
                    "RETURN DISTINCT x.name ORDER BY x.name"):
        if n not in kids:
            kids.append(n)
    wed = _names("MATCH (c:Character {id: $cid})-[:MARRIED_TO]-(x:Character) "
                 "RETURN DISTINCT x.name ORDER BY x.name")
    for n in _names("MATCH (c:Character {id: $cid})-[:WIDOW_OF]-(x:Character) "
                    "RETURN DISTINCT x.name ORDER BY x.name"):   # a lazy table
        if n not in wed:
            wed.append(n)
    return {"children": ", ".join(kids) or "none",
            "spouse": ", ".join(wed) or "none"}


# THE KIN GUARD (bed-council BD, AGENTS.md prompt law 3: a prose ban fails on
# this model class, so the profile's 'none' is enforced after generation): a
# memory, not dealt from a deed, in which the soul speaks of a child or a
# spouse of their own when the profile says they never had one is dropped.
# First person only - "her son" may be anyone's.
_KIN_CHILD_RX = re.compile(
    r"\b(?:my|our)\s+(?:own\s+)?(?:(?:first|second|third|eldest|elder|youngest|"
    r"only|new|newborn|infant|little|baby|late|dead|lost)\s+)*"
    r"(?:sons?|daughters?|child|children|babes?|baby|bairns?|firstborn|infant)\b"
    r"|\bI\s+(?:gave birth|bore (?:a|him|her|them|my))\b", re.I)
_KIN_SPOUSE_RX = re.compile(
    r"\b(?:my|our)\s+(?:(?:late|dead|lost|beloved|new|first|own)\s+)*"
    r"(?:wife|husband|bride|groom|spouse)\b"
    r"|\b(?:my|our)\s+wedding\b|\bI\s+(?:wed|married)\b|\bwe\s+(?:were\s+)?wed\b",
    re.I)


def _guard_kin(conn, cid, data, dates):
    """Drop the memories that give this soul kin _kin_of says they never had.
    Deed-dealt slots are kept (the record is the truth there)."""
    try:
        kin = _kin_of(conn, cid)
    except Exception as exc:
        print(f"[memory] kin guard skipped for {cid}: {exc}")
        return
    checks = [(w, rx) for w, rx, k in (("child", _KIN_CHILD_RX, "children"),
                                        ("spouse", _KIN_SPOUSE_RX, "spouse"))
              if kin.get(k) == "none"]
    if not checks:
        return
    deeds = list((dates or {}).get("deeds") or [])
    keep = []
    for m in data.get("long_term_memories") or []:
        if not isinstance(m, dict):
            keep.append(m)
            continue
        slot = m.get("_slot")
        ds = deeds[slot] if isinstance(slot, int) and slot < len(deeds) else None
        if isinstance(ds, dict) and ds.get("id"):
            keep.append(m)
            continue
        text = f"{m.get('summary') or ''} {m.get('narrative') or ''}"
        hit = next((w for w, rx in checks if rx.search(text)), None)
        if hit:
            print(f"[memory] {cid}: dropped a memory naming a {hit} the soul "
                  f"never had: {str(m.get('summary') or '')[:90]!r}")
            continue
        keep.append(m)
    data["long_term_memories"] = keep


def deal_from_record(conn, cid, dob, game_date, slots, dealt):
    """Overlay the soul's most memorable DEEDS onto dealt memory slots.

    ONE DEALER FOR BOTH DOORS (the lazy memory call and the in-play whole-soul
    call). Returns (slots, dealt, deed_dates, record): `deed_dates[i]` is
    {id, minute, importance} for a slot dealt from a deed (write_parsed dates
    the memory by it and stamps deed_id — R30) or None; `record` is the soul's
    own life record, oldest first. Never raises: on any failure the slots come
    back as dealt (the old free deal)."""
    slots = list(slots or [])
    dealt = list(dealt or [])
    deed_dates = [None] * len(slots)
    record = []
    try:
        from db import annals as _an
        from db import deed_record as _drec
        from db import drama_engine as _de_m
        from db import population_engine as _pe
        from db.deed_kinds_new import ROLE_WEIGHT as _RW
        picks = []
        if slots:
            for dd in _an.deeds_for_memory(conn, cid, 8, today=game_date):
                ddate = (_de_m.date_of_abs(int(dd["minute"]))
                         if int(dd["minute"]) >= 1440 else None)
                age_then = _age_on(dob, ddate) if ddate else None
                # unremembered: one's own birth or naming, anything before five
                if ddate is None or age_then is None or age_then < 5:
                    continue
                line = _drec.lines(conn, cid, [dd["id"]], as_you=False)
                if not line:
                    continue
                picks.append((dd, ddate, age_then, line[0]))
                if len(picks) >= len(slots):
                    break
        for i, (dd, ddate, age_then, line) in enumerate(picks):
            slots[i] = dict(slots[i])
            slots[i]["when"] = {"years_ago": game_date.year - ddate.year,
                                "season": _pe._season_from_month(ddate.month),
                                "you_were": age_then}
            slots[i]["happened"] = line
            if i < len(dealt):
                dealt[i] = ddate
            deed_dates[i] = {"id": dd["id"], "minute": int(dd["minute"]),
                             "importance": int(round(dd["salience"]
                                                     * _RW.get(dd["role"], 1.0)))}
        record = _drec.life_record(conn, cid, viewer=cid, n=8, as_you=False)
    except Exception as _e_rec:
        print(f"[memory_gen] {cid}: record deal skipped: {_e_rec}")
    return slots, dealt, deed_dates, record


# --- Prompt -----------------------------------------------------------------

# The isolated memory call's system message, in pieces (memory_system_prompt
# joins them with the shared MATURE_CONTENT / AUTHENTIC_PROSE / MEMORY_PARTICULARS
# blocks from db.gen_style; the glue newlines live in code). No slots except
# MEMORY_SYS_COUNT's {self_memories}.
MEMORY_SYS_HEAD = (
    "You are an expert medieval world builder writing in 1066.\n"
    "For the ONE character profile given, write ONLY their initial "
    "subjective memories, in a first-person perspective.")

MEMORY_SYS_RULES = (
    "WHO NARRATES, AND WHO ACTS. The one remembering always narrates as "
    "'I', and in these memories there is no other party: 'I' is the one "
    "who acts — save in a memory dealt with 'happened', where the people "
    "it names were there, as it names them.\n"
    "A DEALT PLACE THAT CARRIES A PROPER NAME IS REAL GROUND: the name "
    "belongs to the world and is written as it stands, once. Every other "
    "dealt phrase remains a subject to write to, never words to copy.\n"
    "Where the profile lists small likes, dislikes or an old wound, at "
    "most ONE memory may be the day such a thing was earned — and only "
    "where the dealt facts allow it.\n"
    "THE MEMORIES RELATE TO THE LIFE THE PROFILE SHOWS -- its goals "
    "and its secret. Where the 'secret' names a deed, one long-term "
    "memory is the doing of it, carrying the same particulars the secret "
    "carries.\n"
    "THE PROFILE'S 'memories' LIST IS THE DEAL: the first memory is built "
    "from its first entry, the second from its second.\n"
    "A DEAL ENTRY THAT CARRIES 'happened' IS A THING THAT TRULY HAPPENED: "
    "that memory is of it, as this soul lived it, and the people, the "
    "year and the particulars it names stand as given; its `age_at` is "
    "the 'you_were' it is dealt with.\n"
    "THE PROFILE'S 'record' IS THIS LIFE AS THE HOUSE RECORDED IT. No "
    "memory contradicts it, and no birth, death, wedding or loss is told "
    "that it does not hold.\n"
    "THE PROFILE'S 'children' AND 'spouse' NAME EVERY CHILD AND SPOUSE THIS "
    "SOUL HAS EVER HAD; where they say 'none', there were none. No memory "
    "tells of a child or a spouse they do not name.")

MEMORY_SYS_COUNT = "LONG-TERM MEMORIES: exactly {self_memories}, the soul's own."

# The developer note that once stood before this (an earlier draft, "four of six
# memories", "this codebase's oldest measured lesson") shipped INSIDE the prompt
# and named the very rule it said not to state. One plain line does the job
# (2026-10-20).
MEMORY_SYS_AGE_VOICE = (
    "HOW OLD THEY WERE is the `age_at` field, and the memory is dated by "
    "it; the sentence may name the age as well, since both come from the "
    "same number.\n"
    "Where the profile gives 'voice', the memories are told in that voice.\n"
    "Where the profile lists 'their_dead', a memory that touches one of them "
    "carries the feeling the profile names for that person, in the plain word "
    "for it, as this soul's nature lets it show.")

MEMORY_SYS_SCHEMA = (
    "Return STRICTLY a JSON object matching this schema:\n"
    "{\n"
    "  \"long_term_memories\": [\n"
    "    { \"age_at\": <integer: how old they were when it happened, "
    "at least 5 and no more than their age now>, \"the_deed\": "
    "\"<one sentence, first person: the thing done>\", \"perspective\": "
    "\"<five sentences, first person: the same happening as they tell it "
    "to themselves>\", \"importance\": <integer 1-10> }\n"
    "  ]\n"
    "}")


def memory_system_prompt():
    """The isolated call's whole instruction. The soul's OWN memories ONLY —
    no sheet fields compete for the sampler's attention here, which is the
    point of the module. Rule text is shared with gen_style so this door and
    the old one cannot drift apart.

    Since the clean cut this asks for nothing but `long_term_memories`: no
    edge memories, no lord's recollection, no standing. A babe in arms never
    reaches this prompt at all — write_memories_for skips the call."""
    from prompt_fill import fill
    from db import gen_style as _gs      # through the module: an editor save reaches us
    parts = [
        MEMORY_SYS_HEAD + "\n\n",
        _gs.MATURE_CONTENT, _gs.AUTHENTIC_PROSE, _gs.MEMORY_PARTICULARS,
        MEMORY_SYS_RULES + "\n",
        fill(MEMORY_SYS_COUNT, self_memories=SELF_MEMORIES) + "\n",
        MEMORY_SYS_AGE_VOICE + "\n",
        "\n" + MEMORY_SYS_SCHEMA,
    ]
    return "".join(parts)


def is_infant(payload):
    return bool((payload or {}).get("infant"))


# --- Writer -----------------------------------------------------------------

def _write_memory_node(conn, owner_id, summary, importance, mem_date,
                       about_id=None, narrative=None, mem_time=480,
                       resonance=5, deed_id=""):
    """Write one long_term memory. `narrative` is the five-sentence
    perspective; an empty one is stored as '' (it was NULL until 2026-10-05,
    when Kuzu 0.11.3 was found to scramble a whole STRING column for every
    existing row if a node is inserted with that column NULL), never as a
    copy of the summary — every reader already falls back to the summary on
    an empty narrative (`or` / truthiness: main.py's recollection,
    player_api's dossier and timeline, llm_util), and a copy would print the
    same sentence twice on the dossier. `moments` is written '' for the same
    reason. The caller is responsible for having run
    ensure_memory_node_narrative_column: the
    column is LAZY, and a world that has never had one is the shape a fresh
    forge is in. `mem_time` / `resonance` default to what every backstory
    memory has always been written with (write_moment passes the hour)."""
    import uuid
    mid = f"mem_{uuid.uuid4().hex[:12]}"
    narr = str(narrative).strip() if narrative else ""
    conn.execute(
        "CREATE (m:MemoryNode {id: $id, subjective_summary: $summary, "
        "narrative: $narr, moments: '', "
        "memory_type: 'long_term', current_date: $date, current_time: $tm, "
        "importance: $imp, emotional_resonance: $res, deed_id: $did})",
        {"id": mid, "summary": summary, "narr": narr, "did": str(deed_id or ''),
         "date": mem_date, "imp": importance, "tm": int(mem_time),
         "res": int(resonance)})
    conn.execute(
        "MATCH (c:Character {id: $cid}), (m:MemoryNode {id: $mid}) "
        "CREATE (c)-[:HAS_MEMORY]->(m)", {"cid": owner_id, "mid": mid})
    if about_id:
        conn.execute(
            "MATCH (m:MemoryNode {id: $mid}), (t:Character {id: $tid}) "
            "CREATE (m)-[:ABOUT_CHARACTER]->(t)", {"mid": mid, "tid": about_id})
    return mid


def write_moment(conn, owner_id, summary, importance, now_min, *,
                 about_id=None, narrative=None, resonance=7, deed_id=""):
    """ONE IN-PLAY moment a soul keeps as a long-term memory, dated to the
    world minute it happened (the fade to black's intimate hour, db/
    fade_flow). The same writer as every memory this module makes — never a
    bespoke CREATE elsewhere. -> the memory id, or None on failure."""
    summary = str(summary or "").strip()
    if not owner_id or not summary:
        return None
    try:
        from db import drama_engine as _de
        from db.edge_memory_engine import ensure_memory_node_narrative_column
        ensure_memory_node_narrative_column(conn)
        return _write_memory_node(
            conn, owner_id, summary.replace('"', "'"), int(importance),
            _de.date_of_abs(int(now_min)), about_id=about_id,
            narrative=narrative, mem_time=int(now_min) % 1440,
            resonance=resonance, deed_id=deed_id)
    except Exception as exc:
        print(f"[memory] moment for {owner_id} skipped: {exc}")
        return None


def _date_for_age(dob, age_at, game_date, seed):
    """The date a soul was `age_at`, or None if the age is unusable.

    THE DATE MUST AGREE WITH THE SENTENCE. It used to be dealt independently
    of what the model wrote: memory_when_solo picked a day, the prompt asked
    for "the age at the time in a later clause", and the model answered with
    whatever age it liked. Measured on earth-9: of the 90 long-term memories
    that stated an age, 22 CONTRADICTED their own printed date -- the worst by
    39 years, a six-year-old taking a knife to a kitchen maid.

    So the prose wins and the date is derived from it. The dealt date survives
    only as the fallback for a memory that gives no usable age.
    """
    try:
        age_at = int(age_at)
    except (TypeError, ValueError):
        return None
    if not dob:
        return None
    if isinstance(dob, datetime.datetime):
        dob = dob.date()
    # BOTH sides, or the comparison at the end raises: a date and a datetime
    # are not orderable against each other.
    if isinstance(game_date, datetime.datetime):
        game_date = game_date.date()
    now_age = _age_on(dob, game_date)
    # Under 5 a soul remembers nothing (memory_when_solo refuses a date below
    # it), and nobody remembers a year they have not lived. Clamp rather than
    # drop: the memory is worth keeping even when the model reached past the
    # ends of a life.
    lo = 5
    hi = now_age if isinstance(now_age, int) else age_at
    if hi < lo:
        return None
    age_at = max(lo, min(hi, age_at))
    rng = random.Random(f"{seed}:{age_at}")
    try:
        birthday = dob.replace(year=dob.year + age_at)
    except ValueError:                       # 29 February
        birthday = dob.replace(year=dob.year + age_at, day=28)
    d = birthday + datetime.timedelta(days=rng.randrange(365))
    return d if d <= game_date else game_date



_NAME_STYLE_WORDS = {
    "count", "countess", "duke", "duchess", "king", "queen", "lord", "lady",
    "sir", "earl", "prince", "princess", "bishop", "abbot", "father", "brother",
    "sister", "of", "the", "de", "le", "la", "du", "von", "van",
}


def _partner_floor(conn, subject, game_date):
    """The earliest day a memory NAMING a secret partner may be dated, per
    partner: [(name tokens, floor date)].

    THE DEALT YEAR BINDS THE MEMORY OF THE DEED. assign_secret_partners
    deals one `since` for the pair, floored so both were ADULT_AGE, and the
    secret text is written to it — but the memory that IS the doing of the
    secret took its date from the `age_at` the model wrote, and the model
    does not count. Earth-13 (2026-09-05): the twins' affair was dealt 1064,
    the secret said 1064, and her memory of the hayloft was dated 1061, at
    fourteen. The pair engine then read that memory as a fixed event and
    told it again. So a memory that names the partner is dated no earlier
    than the year dealt, and never before the soul's own adult birthday.
    """
    out = []
    dob = subject.get("dob")
    if isinstance(dob, datetime.datetime):
        dob = dob.date()
    for e in _secrets.load(subject.get("secret")):
        pid = e.get("with")
        if not pid:
            continue
        other = _char_row(conn, pid)
        if not other or not other.get("name"):
            continue
        # A token the two names SHARE (the house: "of Holloway" on both
        # twins) is the keep, not the partner; only the other's own tokens
        # are evidence that a memory names them.
        own = {t.lower() for t in re.findall(r"[A-Za-zÀ-ÿ']+", subject.get("name") or "")}
        toks = [t.lower() for t in re.findall(r"[A-Za-zÀ-ÿ']+", other["name"])
                if len(t) >= 3 and t.lower() not in _NAME_STYLE_WORDS
                and t.lower() not in own]
        if not toks:
            continue
        floors = []
        if e.get("since"):
            try:
                floors.append(datetime.date(int(e["since"]), 1, 1))
            except (TypeError, ValueError):
                pass
        if dob:
            try:
                floors.append(dob.replace(year=dob.year + ROMANCE_MIN))
            except ValueError:                       # 29 February
                floors.append(dob.replace(year=dob.year + ROMANCE_MIN, day=28))
        if floors:
            out.append((toks, max(floors)))
    return out


def _apply_partner_floor(summary, d, floors, game_date):
    low = str(summary or "").lower()
    for toks, floor in floors:
        if any(re.search(rf"\b{re.escape(t)}\b", low) for t in toks) and d < floor:
            return min(floor, game_date)
    return d


def _fallback_date(game_date, seed, dob=None):
    """A date for a memory whose `age_at` was unusable.

    TAKES THE BIRTHDAY INTO ACCOUNT. It used to subtract 10-1000 days from
    today and nothing else, which for a child of five lands two or three years
    old — under NO_MEMORY_AGE, where population_engine refuses a date outright
    — and for a babe lands BEFORE THEY WERE BORN. The window is now clamped to
    open no earlier than the soul's fifth birthday.
    """
    if isinstance(game_date, datetime.datetime):
        game_date = game_date.date()
    rng = random.Random(seed)
    d = game_date - datetime.timedelta(days=rng.randint(10, 1000))
    if dob:
        if isinstance(dob, datetime.datetime):
            dob = dob.date()
        try:
            floor = dob.replace(year=dob.year + NO_MEMORY_AGE)
        except ValueError:                       # 29 February
            floor = dob.replace(year=dob.year + NO_MEMORY_AGE, day=28)
        if floor > game_date:
            # NO VALID DAY EXISTS. The soul has not reached the age at which
            # anyone remembers anything, so the honest answer is no memory —
            # not a memory dated to their fourth year. The caller drops it.
            return None
        if d < floor:
            d = floor
    return d


def write_parsed(conn, cid, data, dates, *, game_date=None):
    """Persist one soul's parsed memory response. Split from the LLM call so
    a probe can drive it with a hand-built dict. Composes beats, cleans
    shapes and screens faith IN THAT ORDER before anything is written.

    Each memory lands as its one-sentence deed in `subjective_summary` and,
    when the model gave one, its five-sentence perspective in `narrative`."""
    from db import population_engine as _pe
    from db.edge_memory_engine import ensure_memory_node_narrative_column
    game_date = _game_date(conn, game_date)

    subject = _char_row(conn, cid)
    if not subject:
        return 0
    sub_age = _age_on(subject.get("dob"), game_date)
    if sub_age is not None and sub_age < _INFANT_AGE:
        # Mechanical, prompt or no prompt: a babe in arms remembers nothing.
        # write_memories_for skips the call entirely, so this is the guard for
        # a caller that hand-built a response dict.
        return 0

    compose_memory_beats(data)
    clean_memory_shapes(data)
    # Each memory remembers its DEAL SLOT before the faith guard may drop one:
    # a dropped first memory used to slide the second onto the first's deed
    # (its id, date and weight) — Argon 10-19.
    for _i, _m in enumerate(data.get("long_term_memories") or []):
        if isinstance(_m, dict):
            _m["_slot"] = _i

    shim = SimpleNamespace(
        name=subject["name"],
        hidden_traits=list(subject["hidden_traits"] or []),
        religion_id=subject["religion_id"],
        secret_religion_id=subject["secret_religion_id"])
    _pe.guard_memories(shim, data)
    _guard_kin(conn, cid, data, dates)

    # The perspective needs somewhere to live. The column is LAZY (Edge
    # Memories added it), so a world forged before it existed — or a probe's
    # hand-built schema — has to be migrated before the first write. Idempotent.
    ensure_memory_node_narrative_column(conn)

    written = 0
    self_dates = list(dates.get("self") or []) if dates else []
    # R30 (Past as Deeds): a slot dealt FROM A DEED is dated by the deed, not
    # by the age the model wrote nor a re-rolled day - the record and the
    # memory must agree on when it happened - and the memory carries the
    # deed's id. `dates["deeds"]` runs parallel to the memories: an entry is
    # {"id": deed id, "minute": abs minute} or None for a slot with no deed.
    deed_slots = list(dates.get("deeds") or []) if dates else []
    floors = _partner_floor(conn, subject, game_date)
    for i, m in enumerate(data.get("long_term_memories") or []):
        i = m.get("_slot", i) if isinstance(m, dict) else i
        ds = deed_slots[i] if i < len(deed_slots) else None
        if isinstance(ds, dict) and ds.get("id") and int(ds.get("minute") or 0) >= 1440:
            from db import drama_engine as _de_r30
            _dm = int(ds["minute"])
            # the deed's own weight is the floor: a wedding remembered at
            # "3" would never reach the core lane (db/recall)
            _imp = max(int(m.get("importance") or 0), int(ds.get("importance") or 0))
            _write_memory_node(conn, cid, m["summary"].replace('"', "'"),
                               min(10, _imp), _de_r30.date_of_abs(_dm),
                               narrative=(m.get("narrative") or "").replace('"', "'"),
                               mem_time=_dm % 1440, deed_id=str(ds["id"]))
            written += 1
            continue
        # THE AGE THE MODEL WROTE DECIDES THE DATE. Only when it gave none
        # usable do we fall back to the dealt day, and then to a random one.
        d = _date_for_age(subject.get("dob"), m.get("age_at"), game_date,
                          f"selfdate:{cid}:{i}")
        if d is None:
            d = (self_dates[i] if i < len(self_dates)
                 else _fallback_date(game_date, f"selfdate:{cid}:{i}",
                                     subject.get("dob")))
        if d is None:
            # Too young to have remembered anything at all: write nothing
            # rather than a day they had not lived. Rare — write_memories_for
            # skips infants outright — but a soul of three or four reaches
            # here, and a dated memory of their second year is a visible lie.
            print(f"[memory_gen] {cid}: memory {i} dropped — no day this soul "
                  f"was old enough to remember")
            continue
        if floors:
            d2 = _apply_partner_floor(m["summary"], d, floors, game_date)
            if d2 != d:
                print(f"[memory_gen] {subject['name']}: memory {i} names the secret "
                      f"partner; dated {d} -> {d2} (the dealt year binds)")
                d = d2
        _write_memory_node(conn, cid, m["summary"].replace('"', "'"),
                           m["importance"], d,
                           narrative=(m.get("narrative") or "").replace('"', "'"))
        written += 1
    return written


def has_memories(conn, cid):
    row = _one(conn, "MATCH (c:Character {id: $cid})-[:HAS_MEMORY]->"
                     "(m:MemoryNode) RETURN count(m)", {"cid": cid})
    return bool(row and row[0])


def write_memories_for(conn, client, cid, *, game_date=None):
    """The dedicated call: build payload, ask, persist. Returns memories
    written. Idempotent (a soul with memories is left alone) and never
    raises; on a failed call it writes NOTHING, so the soul stays cleanly
    retryable instead of branded with canned prose."""
    # THE ANNALS FIRST (Past as Deeds D4): the soul's coloured past is
    # recorded before any memory of it is written, so the memories and the
    # record are drawn from the same history. Idempotent (Character.annals_v)
    # and never raises; a soul already coloured costs one read.
    try:
        from db import annals as _annals
        _annals.ensure_colour(conn, cid)
    except Exception as exc:
        print(f"[memory_gen] annals for {cid} skipped: {exc}")
    try:
        if has_memories(conn, cid):
            return 0
        payload, dates = build_memory_payload(conn, cid, game_date=game_date)
        if not payload:
            return 0
        if is_infant(payload):
            # A BABE IN ARMS SKIPS THE CALL ENTIRELY. She remembers nothing,
            # so the whole round trip existed only to be told to return an
            # empty list. No prompt is built and the model is never asked.
            return 0
        system = memory_system_prompt()
        data = chat_json(client, system, json.dumps(payload, default=str),
                         temperature=0.75, max_tokens=1400, timeout=45.0)
        if not data:
            print(f"[memory_gen] {payload.get('name')}: llm gave nothing — "
                  f"no memories written (retryable)")
            return 0
        return write_parsed(conn, cid, data, dates, game_date=game_date)
    except Exception as exc:
        print(f"[memory_gen] write_memories_for({cid}) failed: {exc}")
        return 0


