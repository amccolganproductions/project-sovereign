"""
Names travel by speech — KNOWS_NAME, the edge between seeing and knowing.

HAS_MET means you have seen a face; KNOWS_NAME means you can put a name to
it. They part ways the moment sneaking and disguise exist: a witness who
does not know your name catches "a figure in servant's wool", and a
stranger in a parley stays "A miller" until somebody SAYS the name aloud.

Rules:
  - Seeded once per world (existing saves keep every name they ever saw:
    all HAS_MET pairs, the player <-> their household, family, and the
    realm's nobles — heraldry makes nobles public figures).
  - Thereafter names spread ONLY through the turn scan: any participant's
    name spoken in an audible line teaches every listener. Whispers teach
    only their audience. Eavesdroppers through doors learn like anyone.
  - Recognition (can this NPC tell WHO the player is, whatever they wear)
    = KNOWS_NAME and HAS_MET — face and name both. Clothing speaks for
    everyone else; see perceived_player.
"""
import re

_SCHEMA = (
    "CREATE REL TABLE KNOWS_NAME (FROM Character TO Character, "
    "via STRING, learned_minute INT64)"
)


def _one(conn, q, params=None):
    res = conn.execute(q, params or {})
    return res.get_next() if res.has_next() else None


def _rows(conn, q, params=None):
    res = conn.execute(q, params or {})
    out = []
    while res.has_next():
        out.append(res.get_next())
    return out


def ensure_schema(conn):
    if conn.__dict__.get("_sov_ddl_name_knowledge"):
        return
    from db import schema as _schema
    _schema.ensure_migrations(conn)
    try:
        conn.execute(_SCHEMA)
        print("Created KNOWS_NAME relationship table.")
    except Exception:
        pass
    conn.__dict__["_sov_ddl_name_knowledge"] = True


# ---------------------------------------------------------------------------
# AN UNSEEN BITER (vampires V9, the user 2026-09-29): "if they are sneaking
# and I didn't see them, [it] doesn't reveal their identity to their victim."
# A bite whose victim does NOT identify the biter (crime_actions.
# identifies_biter) masks the biter from that victim for the talk the bite
# plays in — the parley a right-click Feed opens, or the watched scene the
# idle engine opens. While a mask stands, knows_name / named_set /
# perceived_player / recognises answer as for a stranger, and no KNOWS_NAME
# edge is written for the pair, whatever is said: every door that asks this
# module shows the biter as the eye sees them. In memory only (a restart
# clears it); each context lifts its own masks when its NEXT talk opens
# (unmask(tag)) — never at the close, because the close's own memory writers
# still read the talk under the mask.
# ---------------------------------------------------------------------------
_MASKS = {}     # (viewer_cid, subject_cid) -> tag
# ...and a pair unmasked BY VOICE in that talk (voice_unmask): the viewer
# knows who it is now, face to face, though no meeting is recorded — the
# lord's own perceived_player and crime_actions.identifies_biter read it.
_VOICED = {}    # (viewer_cid, subject_cid) -> tag


def mask_identity(viewer_cid, subject_cid, tag="parley"):
    """`viewer` cannot tell who `subject` is until the mask is lifted."""
    if viewer_cid and subject_cid and viewer_cid != subject_cid:
        _MASKS[(viewer_cid, subject_cid)] = str(tag or "parley")


def unmask(tag=None):
    """Lift every mask under `tag` (all of them when None), and forget who
    was known by voice under it."""
    for book in (_MASKS, _VOICED):
        for k in [k for k, t in book.items() if tag is None or t == tag]:
            book.pop(k, None)


def voiced_known(viewer_cid, subject_cid):
    """Did `viewer` know `subject` by voice in a bite's talk (V9)?"""
    return (viewer_cid, subject_cid) in _VOICED


def is_masked(viewer_cid, subject_cid):
    return (viewer_cid, subject_cid) in _MASKS


def voice_unmask(conn, speaker_cid, text, listeners, now_min=0):
    """IDENTITY BY VOICE on the VICTIM's side (V9, the user 2026-09-29 —
    the doors epic WP4 rule the player already has, mirrored): a masked
    listener who HEARS the masked biter speak may know them now.

    Only VOICED words count (strip_narration): "*I rush up behind them and
    bite their neck*" says nothing aloud, and an empty silent send says
    nothing at all — the mask stands. Voiced words unmask a listener who
    already knows the biter (recognises — face and name both, read as if
    unmasked), or when the biter says their OWN name aloud (the name is
    learned then, as any spoken name is — KNOWS_NAME, never HAS_MET). An
    unmet voice stays a stranger's voice. -> the listeners unmasked."""
    masked = [c for c in (listeners or ()) if (c, speaker_cid) in _MASKS]
    if not masked or not text:
        return []
    voiced = strip_narration(text).strip()
    if not voiced:
        return []
    says_name = False
    try:
        row = _one(conn, "MATCH (c:Character {id: $id}) RETURN c.name",
                   {"id": speaker_cid})
        pat = _name_pattern(row[0] if row else "")
        says_name = bool(pat and pat.search(voiced))
    except Exception:
        says_name = False
    out = []
    for lst in masked:
        tag = _MASKS.pop((lst, speaker_cid), None)
        try:
            known = says_name or recognises(conn, lst, speaker_cid)
            if not known and _one(conn, "MATCH (c:Character {id: $id}) "
                                        "WHERE 'Player' IN c.roles "
                                        "RETURN c.id", {"id": speaker_cid}):
                # the lord's voice, as this soul already sees him (his own
                # household knows him — perceived_player)
                known = bool(perceived_player(
                    conn, lst, {"id": speaker_cid, "name": ""}).get("known"))
        except Exception:
            known = False
        if not known:
            _MASKS[(lst, speaker_cid)] = tag      # still a stranger's voice
            continue
        if says_name:
            ensure_knows_name(conn, lst, speaker_cid, "spoken", now_min)
        _VOICED[(lst, speaker_cid)] = tag or "parley"
        out.append(lst)
        print(f"[names] {lst} knows {speaker_cid} by "
              f"{'the name said' if says_name else 'the voice'}")
    return out


def knows_name(conn, viewer_cid, cid):
    """Directed: does the viewer know this character's name?"""
    if not viewer_cid or not cid:
        return False
    if viewer_cid == cid:
        return True
    if (viewer_cid, cid) in _MASKS:
        return False
    try:
        return bool(_one(
            conn,
            "MATCH (a:Character {id: $a})-[r:KNOWS_NAME]->(b:Character {id: $b}) "
            "RETURN r LIMIT 1", {"a": viewer_cid, "b": cid}))
    except Exception:
        return True  # fail-open to the pre-feature game: everyone named


def named_set(conn, viewer_cid):
    """All ids the viewer can put a name to (one query, for roster loops)."""
    try:
        got = {r[0] for r in _rows(
            conn,
            "MATCH (a:Character {id: $a})-[:KNOWS_NAME]->(b:Character) "
            "RETURN DISTINCT b.id", {"a": viewer_cid})}
        if _MASKS:
            got -= {s for (v, s) in _MASKS if v == viewer_cid}
        return got
    except Exception:
        return None  # signal fail-open to callers


def ensure_knows_name(conn, knower, about, via, minute):
    """Directed, idempotent. Returns True if the edge is new. Never while an
    unseen biter's mask stands for the pair (V9)."""
    if not knower or not about or knower == about:
        return False
    if (knower, about) in _MASKS:
        return False
    try:
        if _one(conn,
                "MATCH (a:Character {id: $a})-[r:KNOWS_NAME]->(b:Character {id: $b}) "
                "RETURN r LIMIT 1", {"a": knower, "b": about}):
            return False
        conn.execute(
            "MATCH (a:Character {id: $a}), (b:Character {id: $b}) "
            "CREATE (a)-[:KNOWS_NAME {via: $v, learned_minute: $m}]->(b)",
            {"a": knower, "b": about, "v": via, "m": int(minute)})
        return True
    except Exception:
        return False


# ---------------------------------------------------------------------------
# One-time seeding — keeps existing saves sane (nobody un-learns a name they
# were already shown) and gives fresh worlds their common knowledge.
# ---------------------------------------------------------------------------

def ensure_name_knowledge(conn):
    ensure_schema(conn)
    try:
        if _one(conn, "MATCH (:Character)-[r:KNOWS_NAME]->(:Character) RETURN r LIMIT 1"):
            return  # seeded already — names move by speech from here on
    except Exception:
        return

    pid = None
    row = _one(conn, "MATCH (c:Character) WHERE 'Player' IN c.roles RETURN c.id")
    if row:
        pid = row[0]

    pairs = set()

    # 1. Every face already met was shown with a name — keep faith with it.
    for a, b in _rows(conn,
                      "MATCH (a:Character)-[:HAS_MET]->(b:Character) "
                      "RETURN a.id, b.id"):
        pairs.add((a, b))
        pairs.add((b, a))

    if pid:
        # 2. The player's own household knows their lord, and he them.
        home = _one(conn,
                    "MATCH (f:LocationNode)-[:CONTAINS]->(:LocationNode)"
                    "-[:CONTAINS]->(r:LocationNode)<-[:SLEEPS_AT]-(c:Character {id: $p}) "
                    "WHERE f.type = 'Fortification' RETURN f.id LIMIT 1", {"p": pid})
        if home:
            for (cid,) in _rows(conn,
                                "MATCH (f:LocationNode {id: $f})-[:CONTAINS]->"
                                "(b:LocationNode)<-[:LOCATED_IN]-(c:Character) "
                                "WHERE b.type = 'Structure' "
                                "AND coalesce(c.is_placeholder, false) = false "
                                "RETURN DISTINCT c.id",
                                {"f": home[0]}):
                pairs.add((pid, cid))
                pairs.add((cid, pid))
        # 3. Blood and marriage.
        for (cid,) in _rows(conn,
                            "MATCH (c:Character {id: $p})-"
                            "[:IS_PARENT_OF|IS_CHILD_OF|MARRIED_TO]-(k:Character) "
                            "RETURN DISTINCT k.id", {"p": pid}):
            pairs.add((pid, cid))
            pairs.add((cid, pid))
        # 4. Heraldry: nobles are public figures — and every noble has heard
        #    of the Count of Oakhaven.
        for (cid,) in _rows(conn,
                            "MATCH (c:Character) WHERE coalesce(c.is_noble, false) = true "
                            "RETURN c.id"):
            pairs.add((pid, cid))
            pairs.add((cid, pid))

    made = 0
    for a, b in sorted(pairs):
        if a and b and a != b and ensure_knows_name(conn, a, b, "seeded", 0):
            made += 1
    print(f"Seeded KNOWS_NAME: {made} edges.")


def ensure_household_names(conn):
    """The lord and his named household know each other — re-runnable.

    The one-time seeding above runs at world birth, BEFORE the keep's
    interior materializes: at that moment the household's LOCATED_IN is the
    bare Fortification (no structures), so the household query found nobody
    and the player's own marshal stayed 'A marshal' forever. This pass runs
    every startup and is idempotent per pair; placeholders (UUID names)
    still stay anonymous to the PLAYER until met — but every servant,
    placeholder or not, knows their own lord's name (staff->player only;
    a handmaid who calls her master 'the Duke' in the third person to his
    face was this edge missing)."""
    pid_row = _one(conn, "MATCH (c:Character) WHERE 'Player' IN c.roles RETURN c.id")
    if not pid_row:
        return 0
    pid = pid_row[0]
    fort = _one(conn,
                "MATCH (c:Character {id: $p})-[:HOLDS_TITLE]->(:TitleNode)"
                "-[:CAPITAL_LOCATION]->(cap:LocationNode)-[:CONTAINS]->(f:LocationNode) "
                "WHERE f.type = 'Fortification' RETURN f.id LIMIT 1", {"p": pid})
    if not fort:
        return 0
    made = 0
    # Two explicit queries, not CONTAINS*0..2 — Kuzu's zero-hop case is
    # unreliable, and it is exactly the pre-materialization household (souls
    # LOCATED_IN the bare Fortification itself) this pass exists to catch.
    residents = _rows(conn,
                      "MATCH (c:Character)-[:LOCATED_IN]->(f:LocationNode {id: $f}) "
                      "WHERE coalesce(c.is_dead, false) = false "
                      "RETURN DISTINCT c.id, c.name", {"f": fort[0]})
    residents += _rows(conn,
                       "MATCH (f:LocationNode {id: $f})-[:CONTAINS*1..2]->"
                       "(l:LocationNode)<-[:LOCATED_IN]-(c:Character) "
                       "WHERE coalesce(c.is_dead, false) = false "
                       "RETURN DISTINCT c.id, c.name", {"f": fort[0]})
    # WHOSE NAMES THE LORD ARRIVES KNOWING: his council and his page, and no
    # one else. The guard below was meant to keep placeholders anonymous to
    # him — but it tests for a UUID-SHAPED NAME, and a placeholder is given a
    # perfectly ordinary name at generation ("Derbforgaill Smith"); only
    # `is_placeholder` marks it as a soul with no sheet behind it. So the test
    # never fired, and every boot taught him another few dozen names of people
    # he has never laid eyes on. Matched to the HAS_MET rule in
    # household_generator.ensure_station_relations so the two cannot drift.
    try:
        from db.household_generator import _player_and_circle
        _, circle = _player_and_circle(conn)
    except Exception as exc:
        print(f"[names] player circle unavailable ({exc}) — lord learns none")
        circle = set()
    for (cid, name) in residents:
        # Staff->lord always: the household knows whose bread they eat.
        # (Safe from repair_placeholder_leak — that strips only edges
        # POINTING AT placeholders, and here the object is the player.)
        if ensure_knows_name(conn, cid, pid, "seeded", 0):
            made += 1
        if not name or (len(name) == 36 and name.count("-") == 4):
            continue  # an unnamed head teaches the PLAYER nothing
        if cid not in circle:
            continue  # he learns the rest of the household by meeting it
        if ensure_knows_name(conn, pid, cid, "seeded", 0):
            made += 1
    if made:
        print(f"Seeded household KNOWS_NAME: {made} edges.")
    return made


def repair_placeholder_leak(conn):
    """One-time doctor for saves born before the household seed (above)
    excluded placeholders: it granted KNOWS_NAME to every soul merely
    LOCATED_IN a Structure of the player's home Fortification, un-met
    staff included. Strips only edges with via='seeded' where no HAS_MET
    exists — anyone actually met since keeps their name. Re-runnable and
    cheap once healed (the match returns nothing on a clean save)."""
    try:
        conn.execute(
            "MATCH (a:Character)-[r:KNOWS_NAME {via: 'seeded'}]->(b:Character) "
            "WHERE coalesce(b.is_placeholder, false) = true "
            "AND NOT EXISTS { MATCH (a)-[:HAS_MET]-(b) } "
            "DELETE r")
    except Exception as e:
        print(f"KNOWS_NAME placeholder-leak repair skipped: {e}")


def _station_seed(conn, now_min=0, only_rulers=None):
    """Batched station KNOWS_NAME seeding (via='station').

    Every living soul aged 5+ (not the player) learns the name of its own
    ruler (from db/lieges.py), that ruler's liege, and each of their spouses
    and heirs. When `only_rulers` is provided, runs only for subjects whose
    ruler chain intersects `only_rulers`.
    """
    import datetime
    from db import ages as _ages
    from db import lieges as _lieges

    ensure_schema(conn)
    now_m = int(now_min or 0)

    today = None
    if now_m >= 1440:
        today = datetime.date.fromordinal(now_m // 1440)
    else:
        gs = _one(conn, "MATCH (g:GameState) RETURN g.current_date")
        today = gs[0] if gs else None
    if isinstance(today, datetime.datetime):
        today = today.date()
    if today is None:
        today = datetime.date(1066, 9, 15)

    pid = _lieges.player_id(conn)
    top_tiers = _lieges.top_tiers_of(conn)
    rulers = set(top_tiers) | ({pid} if pid else set())
    liege_map = _lieges.lieges_of(conn)

    living_map = {}
    for cid, dob, roles, serves, council, home_id in _rows(
        conn,
        "MATCH (c:Character) WHERE coalesce(c.is_dead, false) = false "
        "RETURN c.id, c.dob, c.roles, coalesce(c.serves_cid, ''), "
        "coalesce(c.council_of, ''), coalesce(c.home_id, '') ORDER BY c.id",
    ):
        living_map[cid] = {
            "dob": dob,
            "roles": [str(r) for r in (roles or []) if r],
            "serves": str(serves or ""),
            "council": str(council or ""),
            "home_id": str(home_id or ""),
        }
    if not living_map:
        return 0

    spouses_of = {}
    for a, b in _rows(
        conn,
        "MATCH (a:Character)-[:MARRIED_TO]-(b:Character) "
        "WHERE coalesce(a.is_dead, false) = false "
        "AND coalesce(b.is_dead, false) = false "
        "RETURN a.id, b.id",
    ):
        if a != b:
            spouses_of.setdefault(a, set()).add(b)
            spouses_of.setdefault(b, set()).add(a)

    widow_spouses_of = {}
    try:
        for a, b in _rows(
            conn,
            "MATCH (a:Character)-[:WIDOW_OF]-(b:Character) RETURN a.id, b.id",
        ):
            if a != b:
                widow_spouses_of.setdefault(a, set()).add(b)
    except Exception:
        pass

    all_parents = {}
    all_children = {}
    for q in (
        "MATCH (p:Character)-[:IS_PARENT_OF]->(c:Character) RETURN p.id, c.id",
        "MATCH (c:Character)-[:IS_CHILD_OF]->(p:Character) RETURN p.id, c.id",
    ):
        for p_id, c_id in _rows(conn, q):
            if p_id and c_id and p_id != c_id:
                all_parents.setdefault(c_id, set()).add(p_id)
                all_children.setdefault(p_id, set()).add(c_id)

    living_parents = {
        c_id: {p_id for p_id in pset if p_id in living_map}
        for c_id, pset in all_parents.items()
    }
    living_children = {
        p_id: {c_id for c_id in cset if c_id in living_map}
        for p_id, cset in all_children.items()
    }

    def _house_ruler_of(cid):
        sibs = {
            s_id
            for p_id in all_parents.get(cid, ())
            for s_id in all_children.get(p_id, ())
            if s_id != cid and s_id in living_map
        }
        grand = {
            g_id
            for p_id in all_parents.get(cid, ())
            for g_id in living_parents.get(p_id, ())
            if g_id != cid
        }
        for circle in (
            spouses_of.get(cid, ()),
            living_parents.get(cid, ()),
            sibs,
            grand,
            living_children.get(cid, ()),
        ):
            cset = {x for x in circle if x and x != cid}
            if not cset:
                continue
            if pid and pid in cset:
                return pid
            ranked = {x: top_tiers[x] for x in cset if x in top_tiers}
            if ranked:
                return sorted(
                    ranked, key=lambda x: (-_lieges._tier_rank(ranked[x]), x)
                )[0]
        return None

    # Location hierarchy and fort/capital holders (matching lieges.ruler_of_subject
    # and household_roles.lord_of_keep).
    loc_type = {
        lid: str(ltype or "")
        for lid, ltype in _rows(
            conn, "MATCH (l:LocationNode) RETURN l.id, coalesce(l.type, '')"
        )
    }
    parent_loc = {}
    for ch_id, p_id in _rows(
        conn,
        "MATCH (p:LocationNode)-[:CONTAINS]->(c:LocationNode) "
        "RETURN c.id, p.id ORDER BY c.id, p.id",
    ):
        parent_loc.setdefault(ch_id, p_id)

    tier_rank = {"Count": 2, "Duke": 3, "King": 4, "Emperor": 5}
    fort_lord = {}
    cap_lord = {}
    for f_id, cap_id, c_id, tier in _rows(
        conn,
        "MATCH (c:Character)-[:HOLDS_TITLE]->(t:TitleNode), "
        "(t)-[:CAPITAL_LOCATION]->(cap:LocationNode)-[:CONTAINS]->(f:LocationNode) "
        "WHERE coalesce(c.is_dead, false) = false "
        "AND (f.type = 'Fortification' OR f.type = 'Fort') "
        "RETURN f.id, cap.id, c.id, t.tier ORDER BY c.id",
    ):
        rk = tier_rank.get(tier, 1)
        if rk > fort_lord.get(f_id, (-1, None))[0]:
            fort_lord[f_id] = (rk, c_id)
        if rk > cap_lord.get(cap_id, (-1, None))[0]:
            cap_lord[cap_id] = (rk, c_id)

    for f_id, c_id, tier in _rows(
        conn,
        "MATCH (c:Character)-[:HOLDS_TITLE]->(t:TitleNode)"
        "-[:CAPITAL_LOCATION]->(f:LocationNode) "
        "WHERE coalesce(c.is_dead, false) = false "
        "RETURN f.id, c.id, t.tier ORDER BY c.id",
    ):
        rk = tier_rank.get(tier, 1)
        if loc_type.get(f_id) in ("Fortification", "Fort"):
            if rk > fort_lord.get(f_id, (-1, None))[0]:
                fort_lord[f_id] = (rk, c_id)
        if rk > cap_lord.get(f_id, (-1, None))[0]:
            cap_lord[f_id] = (rk, c_id)

    located_in = {}
    for c_id, l_id in _rows(
        conn,
        "MATCH (c:Character)-[:LOCATED_IN]->(l:LocationNode) "
        "WHERE coalesce(c.is_dead, false) = false "
        "RETURN c.id, l.id ORDER BY c.id, l.id",
    ):
        located_in.setdefault(c_id, l_id)

    sleeps_at = {}
    for c_id, l_id in _rows(
        conn,
        "MATCH (c:Character)-[:SLEEPS_AT]->(l:LocationNode) "
        "WHERE coalesce(c.is_dead, false) = false "
        "RETURN c.id, l.id ORDER BY c.id, l.id",
    ):
        sleeps_at.setdefault(c_id, l_id)

    def _climb_fort(start_id):
        cur = start_id
        for _ in range(7):
            if not cur:
                return None
            if loc_type.get(cur) in ("Fortification", "Fort"):
                return cur
            cur = parent_loc.get(cur)
        return None

    def _climb_cap(start_id):
        cur = start_id
        for _ in range(7):
            if not cur:
                return None
            if cur in cap_lord:
                return cap_lord[cur][1]
            cur = parent_loc.get(cur)
        return None

    # Resident ruler / councillor fallback per fort (matching lord_of_keep).
    fort_residents = {}
    for c_id, info in living_map.items():
        f_id = (
            _climb_fort(located_in.get(c_id))
            or _climb_fort(sleeps_at.get(c_id))
            or _climb_fort(info["home_id"])
        )
        if f_id:
            fort_residents.setdefault(f_id, []).append(c_id)
    for f_id, res_cids in fort_residents.items():
        if f_id in fort_lord:
            continue
        res_sorted = sorted(res_cids)
        picked = next((c for c in res_sorted if c in rulers), None)
        if not picked:
            for c in res_sorted:
                c_lord = living_map[c]["council"]
                if c_lord and c_lord in living_map:
                    picked = c_lord
                    break
        if picked:
            fort_lord[f_id] = (1, picked)

    def _ruler_of_subject_fast(cid):
        if cid in rulers:
            return liege_map.get(cid)
        info = living_map.get(cid)
        if not info:
            return None
        for lord in (info["serves"], info["council"]):
            if not lord or lord == cid or lord not in living_map:
                continue
            if lord in rulers:
                return lord
            up = _house_ruler_of(lord)
            if up and up != cid:
                return up
        head = _house_ruler_of(cid)
        if head and head != cid:
            return head
        for start in (located_in.get(cid), sleeps_at.get(cid), info["home_id"]):
            f_id = _climb_fort(start)
            if f_id and f_id in fort_lord:
                lord = fort_lord[f_id][1]
                if lord and lord != cid:
                    return lord
        for start in (located_in.get(cid), sleeps_at.get(cid), info["home_id"]):
            lord = _climb_cap(start)
            if lord and lord != cid:
                return lord
        return None

    # Heirs of each ruler (first in line on HEIR_TO per held title, plus any
    # living child carrying the 'Heir' role).
    heirs_of = {}
    try:
        from db import death_engine as _de_heir
        _secret_child = _de_heir.is_secret_lover_child
    except Exception:
        _secret_child = None

    seen_title_heir = set()
    for h_id, t_id, k_id, rank in _rows(
        conn,
        "MATCH (h:Character)-[:HOLDS_TITLE]->(t:TitleNode)<-[r:HEIR_TO]-(k:Character) "
        "WHERE coalesce(h.is_dead, false) = false "
        "AND coalesce(k.is_dead, false) = false "
        "RETURN h.id, t.id, k.id, coalesce(r.line_of_succession, 1) "
        "ORDER BY h.id, t.id, r.line_of_succession, k.id",
    ):
        if (h_id, t_id) in seen_title_heir:
            continue
        if _secret_child and _secret_child(conn, k_id):
            continue
        seen_title_heir.add((h_id, t_id))
        if k_id != h_id:
            heirs_of.setdefault(h_id, set()).add(k_id)

    for r_id in rulers:
        for k_id in living_children.get(r_id, ()):
            if "Heir" in living_map.get(k_id, {}).get("roles", ()):
                heirs_of.setdefault(r_id, set()).add(k_id)

    def _entourage(r_id):
        if not r_id or r_id not in living_map:
            return set()
        out = {r_id}
        out |= spouses_of.get(r_id, set())
        out |= widow_spouses_of.get(r_id, set())
        out |= heirs_of.get(r_id, set())
        return out

    entourage_by_ruler = {r_id: _entourage(r_id) for r_id in rulers}

    have_name = {
        (a, b)
        for a, b in _rows(
            conn, "MATCH (a:Character)-[:KNOWS_NAME]->(b:Character) RETURN a.id, b.id"
        )
    }

    def _age_of(dob):
        if dob is None:
            return None
        if isinstance(dob, datetime.datetime):
            dob = dob.date()
        return (
            today.year
            - dob.year
            - ((today.month, today.day) < (dob.month, dob.day))
        )

    todo = []
    for cid, info in sorted(living_map.items()):
        if cid == pid:
            continue
        if _ages.is_small_child(_age_of(info["dob"])):
            continue
        own_ruler = _ruler_of_subject_fast(cid)
        ruler_liege = liege_map.get(own_ruler) if own_ruler else None
        chain = [r for r in ((cid if cid in rulers else None), own_ruler, ruler_liege) if r]
        if not chain:
            continue
        if only_rulers is not None and not (set(chain) & only_rulers):
            continue
        targets = set()
        for r_id in chain:
            targets |= entourage_by_ruler.get(r_id) or _entourage(r_id)
        for t_id in sorted(targets):
            if not t_id or t_id == cid:
                continue
            if (cid, t_id) in have_name or (cid, t_id) in _MASKS:
                continue
            todo.append({"a": cid, "b": t_id})
            have_name.add((cid, t_id))

    if not todo:
        return 0

    made = 0
    chunk = 1000
    for i in range(0, len(todo), chunk):
        batch = todo[i:i + chunk]
        try:
            conn.execute(
                "UNWIND $rows AS r "
                "MATCH (a:Character {id: r.a}), (b:Character {id: r.b}) "
                "CREATE (a)-[:KNOWS_NAME {via: 'station', learned_minute: $m}]->(b)",
                {"rows": batch, "m": now_m},
            )
            made += len(batch)
        except Exception:
            for r in batch:
                if ensure_knows_name(conn, r["a"], r["b"], "station", now_m):
                    made += 1
    return made


def ensure_station_names(conn, now_min=0):
    """Every living soul aged 5+ (not the player) KNOWS_NAME of its own ruler,
    that ruler's liege, and each of their spouses and their heirs — via
    'station'. Batched UNWIND, idempotent, skips pairs that already have any
    KNOWS_NAME edge.
    """
    made = _station_seed(conn, now_min=now_min, only_rulers=None)
    if made:
        print(f"Seeded station KNOWS_NAME: {made} edges.")
    return made


def station_names_for(conn, ruler_ids, now_min=0):
    """Re-run station name seeding only for the subjects of `ruler_ids`
    (called on succession)."""
    if not ruler_ids:
        return 0
    if isinstance(ruler_ids, str):
        ruler_ids = [ruler_ids]
    target = {str(r) for r in ruler_ids if r}
    if not target:
        return 0
    made = _station_seed(conn, now_min=now_min, only_rulers=target)
    if made:
        print(f"Seeded station KNOWS_NAME for {len(target)} ruler(s): {made} edges.")
    return made


# ---------------------------------------------------------------------------
# The turn scan — a spoken name teaches every listener.
# ---------------------------------------------------------------------------

# Address styles the generators fold INTO c.name ("Lady Elfgifu Shepherd",
# "Sister Aldith"). They are forms of address, not names: hearing "the Lady"
# across a hall must not teach you which lady. Mirrors the client's rail
# TITLES set (ParleyRail.ts) — keep the two in step.
_HONORIFICS = {
    "emperor", "empress", "king", "queen", "duke", "duchess",
    "count", "countess", "earl", "prince", "princess",
    "lord", "lady", "sir", "dame", "baron", "baroness",
    "bishop", "abbot", "abbess", "prior", "prioress",
    "father", "mother", "sister", "brother",
    "sheriff", "thegn", "master", "mistress",
}


def _name_pattern(full_name):
    """Match the full name, the style-plus-given pair ('Lady Elfgifu'), or
    the given name alone (>=3 chars, so 'Al' or a stray article can't teach
    anything). A bare honorific NEVER matches: 'attend the Lady' names
    nobody, however many ladies are in the room. Word-bounded,
    case-insensitive."""
    full = (full_name or "").strip()
    if not full or (len(full) == 36 and full.count("-") == 4):
        return None  # unnamed UUID placeholders teach nothing
    tokens = full.split()
    i = 0
    while i < len(tokens) and tokens[i].rstrip(".").lower() in _HONORIFICS:
        i += 1
    given = tokens[i] if i < len(tokens) else None
    if not given:
        return None  # a name that is all style teaches nothing
    parts = [re.escape(full)]
    if i > 0:  # "Lady Elfgifu" spoken together names her as surely as all three
        parts.append(re.escape(" ".join(tokens[:i + 1])))
    if len(given) >= 3 and given.lower() != full.lower():
        parts.append(re.escape(given))
    if len(parts) == 1 and len(given) < 3:
        return None
    return re.compile(r"\b(" + "|".join(parts) + r")\b", re.IGNORECASE)


def strip_narration(text):
    """Cut *stage-direction* spans out of a turn's text. The narrator speaks
    to the AUDIENCE, not the room — '*Elfgifu curtsies*' shows a gesture,
    it does not say her name aloud. Feed the scan only what was voiced."""
    return re.sub(r"\*[^*\n]*\*", " ", text or "")


# WHO ELSE WANTS TO KNOW A NAME WAS HEARD — heard, not learned: the edge may
# well exist already. The room-lighting epic's darkness is the first: a
# figure in an unlit room is identified by its name spoken aloud, and a wife
# the lord has known for twenty years is still only a shape until she says
# it. A registry, so this module (the ONE place names are scanned) never
# imports main. A hook is called as fn(conn, cid, listeners) and may never
# break the scan.
_HEARD_HOOKS = []


def register_heard_hook(fn):
    if fn not in _HEARD_HOOKS:
        _HEARD_HOOKS.append(fn)


def _notify_heard(conn, cid, listeners):
    for fn in list(_HEARD_HOOKS):
        try:
            fn(conn, cid, listeners)
        except Exception as exc:
            print(f"[names] heard hook skipped: {exc}")


# ...and its other half: WHO IS ONLY A SHAPE TO THE VIEWER right now. The
# narrator writes every stage direction with true names ('*Agnes wipes her
# hands*'); in an unlit room the player cannot see whose hands, however well
# he knows her, so mask_names_in_text swaps those names too. A hook is called
# as fn(conn, viewer_id) -> {cid: label} and may never break the masking.
_SHAPE_HOOKS = []


def register_shape_hook(fn):
    if fn not in _SHAPE_HOOKS:
        _SHAPE_HOOKS.append(fn)


def _shapes_for(conn, viewer_id):
    out = {}
    for fn in list(_SHAPE_HOOKS):
        try:
            out.update(fn(conn, viewer_id) or {})
        except Exception as exc:
            print(f"[names] shape hook skipped: {exc}")
    return out


# ...and WHO WAS HEARD SPEAKING AT ALL (doors epic WP4, identity by voice):
# a line VOICED by a soul reached these listeners, name or no name. The
# user's rule: in the dark (or through a door) you do not know who it is
# until they say something — then you know the voice of anyone you already
# know. Fired from the same turn scan as the heard-hooks, so the payload
# built after the scan already reads the soul as identified. A hook is
# called as fn(conn, speaker_cid, listeners) and may never break the scan.
_LINE_HOOKS = []


def register_line_hook(fn):
    if fn not in _LINE_HOOKS:
        _LINE_HOOKS.append(fn)


def notify_line_heard(conn, speaker_cid, text, listeners):
    """A line from `speaker_cid` reached `listeners`. Only VOICED words count:
    a turn that is all *stage direction* said nothing aloud."""
    if not speaker_cid or not _LINE_HOOKS:
        return
    if not strip_narration(text or "").strip():
        return
    for fn in list(_LINE_HOOKS):
        try:
            fn(conn, speaker_cid, listeners)
        except Exception as exc:
            print(f"[names] line hook skipped: {exc}")


def scan_text_for_names(conn, text, participants, listeners, now_min,
                        via="spoken", voiced=None):
    """participants: [(cid, full_name)] whose names might be in the text.
    listeners: cids within earshot. Every listener learns every name found.
    voiced: [(speaker_cid, their own words)] — who SPOKE in this text, for
    the line-hooks (a voice heard, whatever it said)."""
    for _spk, _words in (voiced or ()):
        notify_line_heard(conn, _spk, _words, listeners)
    if not text:
        return 0
    taught = 0
    for cid, full in participants:
        pat = _name_pattern(full)
        if not pat or not pat.search(text):
            continue
        if _HEARD_HOOKS:
            _notify_heard(conn, cid, listeners)
        for lst in listeners:
            if lst != cid and ensure_knows_name(conn, lst, cid, via, now_min):
                taught += 1
    return taught


def _speaker_true_facts(conn, cid, now_min):
    """(roles, age, faith_name) of `cid` as they TRULY stand in the graph.

    ONE MATCH: roles and dob live on the Character node, the open faith on its
    FOLLOWS_RELIGION edge. `soul.load_soul` reads the `soul` COLUMN (likes, the
    wound, voice...), which holds none of these - the scan below used to ask it
    for a bare cid, read {} for everyone, and so no listener ever learned a
    trade, a faith or an age from hearing it said. `age` is whole years on the
    clock's day (`now_min` is abs minutes; with no usable clock the GameState
    date answers), None when the soul has no date of birth.
    """
    row = _one(conn,
               "MATCH (c:Character {id: $id}) "
               "OPTIONAL MATCH (c)-[:FOLLOWS_RELIGION]->(r:ReligionNode) "
               "RETURN c.roles, c.dob, r.name ORDER BY r.name",
               {"id": cid})
    if not row:
        return [], None, ""
    roles = [str(r) for r in (row[0] or []) if r]
    dob, faith = row[1], (row[2] or "")
    age = None
    if dob is not None:
        import datetime
        if isinstance(dob, datetime.datetime):
            dob = dob.date()
        today = None
        if now_min and now_min >= 1440:
            today = datetime.date.fromordinal(int(now_min) // 1440)
        else:
            gs = _one(conn, "MATCH (g:GameState) RETURN g.current_date")
            today = gs[0] if gs else None
        if today is not None:
            age = (today.year - dob.year
                   - ((today.month, today.day) < (dob.month, dob.day)))
    return roles, age, faith


def scan_text_for_facts(conn, text, speaker_cid, participants, listeners, now_min):
    """Scan spoken dialogue for stated facts (age, faith, trade) and write
    KNOWS_FACT edges to listeners in real-time mid-conversation.

    The speaker's words are matched against the speaker's TRUE facts, read
    from the graph (_speaker_true_facts): a soul who states her own trade,
    faith or age teaches it; a false statement matches nothing true and
    teaches nothing. The write is familiarity.ensure_fact, whose own
    provable() gate still refuses a fact the graph has nothing behind."""
    if not text or not speaker_cid:
        return 0
    try:
        from db import familiarity
        low = text.lower()
        speaker_p = next((p for p in participants if p[0] == speaker_cid), None)
        if not speaker_p:
            return 0
        s_cid, s_name = speaker_p
        taught = 0
        roles, age, faith = _speaker_true_facts(conn, s_cid, now_min)

        def _teach(key):
            n = 0
            for lst in listeners:
                if lst != s_cid and familiarity.ensure_fact(
                        conn, lst, s_cid, key, via="said", minute=now_min):
                    n += 1
            return n

        # 1. Trade scan. The roles are the trade; the mechanics' brackets
        # (Shadow, Contact, Player...: this module's _GENERIC_ROLES) name no
        # trade a soul could say, and "shadow" is an ordinary word.
        _not_trades = ({"character", "resident", "household", "npc"}
                       | {g.lower() for g in _GENERIC_ROLES})
        for term in roles:
            t_clean = str(term or "").strip().lower()
            if t_clean and len(t_clean) > 3 and t_clean not in _not_trades:
                if re.search(r"\b" + re.escape(t_clean) + r"\b", low):
                    taught += _teach("trade")

        # 2. Faith scan
        f_clean = str(faith or "").strip().lower()
        if f_clean and len(f_clean) > 3:
            if re.search(r"\b" + re.escape(f_clean) + r"\b", low) or any(w in low for w in ("faith", "baptized", "church", "altar")):
                taught += _teach("faith")

        # 3. Age scan
        if age is not None and age > 0 and re.search(r"\b" + str(age) + r"\b", low):
            taught += _teach("age")
        return taught
    except Exception as exc:
        print(f"[facts] stated-fact scan skipped: {exc}")
        return 0


def hear_line(conn, speaker_cid, speech, cast, now_min, listeners=None):
    """A line `speaker_cid` voiced to a room, for the paths with no
    resolve_turn behind them (an intrusion's first words, an armed verb's
    performance, a drama act): the voice heard, every name said in it (anyone's),
    and the speaker's own stated trade / faith / age - the same two scans the
    turn runs, so a stranger who gives her name in one of these lines is no
    longer a shape. `cast` is the dicts ({id, name}) whose names may be said;
    `listeners` (cids) defaults to all of them - pass the earshot narrower for
    a whisper. Only VOICED words count (*stage direction* is cut). Never
    raises; returns the facts and names taught."""
    try:
        voiced = strip_narration(speech or "")
        if not speaker_cid or not voiced.strip():
            return 0
        participants = [(c["id"], c["name"]) for c in cast or ()
                        if c.get("id") and c.get("name")]
        hearers = (list(listeners) if listeners is not None
                   else [c["id"] for c in cast or () if c.get("id")])
        taught = scan_text_for_names(conn, voiced, participants, hearers,
                                     now_min, voiced=[(speaker_cid, voiced)])
        taught += scan_text_for_facts(conn, voiced, speaker_cid, participants,
                                      hearers, now_min)
        return taught
    except Exception as exc:
        print(f"[names] hear_line skipped: {exc}")
        return 0


# ---------------------------------------------------------------------------
# Forward perception — what the PLAYER may call an NPC. The one place the
# "known ? name : descriptor" decision lives; every list, dossier, hail,
# knock and death notice routes through it. The physique figure bundle
# does NOT ride this gate: a body belongs to the MET (HAS_MET), because
# knowing of Duke Aldric is not recognizing which hooded man he is —
# presence surfaces pass known=(met AND named) so a famous stranger stays
# a station-labeled wisp.
#
# Deliberately checks KNOWS_NAME alone, never HAS_MET: names travel by
# gossip, so you can know of a face you have never met. The REVERSE
# direction (what an NPC perceives of the player) is perceived_player
# below — that one wants face AND name, and honours disguise. Keep them
# apart.
# ---------------------------------------------------------------------------

# Roles that describe a mechanic, not a person a stranger could see.
# "Household" marks fort staff in bulk (household_generator stacks it under
# the trade: ["Resident", "Household", "Handmaid"]) — skip it so the eye
# lands on the trade, not the payroll ("A handmaid", never "A household").
_GENERIC_ROLES = {"Shadow", "Contact", "Resident", "Staff", "Player",
                  "Household"}


_NO_TIER = object()


def descriptor(roles, title_tier=_NO_TIER):
    """What a stranger looks like from across the street: 'A peasant',
    'An innkeeper' — never their name, never an internal role.

    `title_tier` is the soul's derived top tier (lieges.top_tiers_of; None
    for the landless). A stamped Ruler/Duke/Count role is a title word and
    is skipped unless he truly holds a title; left out, the old reading."""
    if title_tier is not _NO_TIER and title_tier is None:
        from db import lieges as _lieges
        roles = _lieges.strip_title_roles(roles)
    role = next((r for r in (roles or []) if r and r not in _GENERIC_ROLES), None)
    label = (role or "stranger").strip().lower()
    article = "An" if label[:1] in "aeiou" else "A"
    return f"{article} {label}"


_TITLE_PREFIX_TIER = (("Kingdom of ", "King"), ("Duchy of ", "Duke"),
                      ("County of ", "Count"))
_TIER_ORDER = {"King": 0, "Duke": 1, "Count": 2}


def stranger_descriptor(roles, gender=None, age=None, is_noble=False,
                        titles=None):
    """Descriptor with eyes: station first — regalia reads across a hall
    even when the name does not ('A countess', 'A noble gentleman') — then
    the trade if any, else what age and build tell ('A girl', 'An old
    man'). With the extra hints omitted it is descriptor()."""
    tier = None
    for t in titles or []:
        for prefix, tr in _TITLE_PREFIX_TIER:
            if str(t).startswith(prefix) and (
                    tier is None or _TIER_ORDER[tr] < _TIER_ORDER[tier]):
                tier = tr
    if tier:
        try:
            from db.world_params import TIER_STYLE
            style = TIER_STYLE.get(tier, (tier, tier))[
                1 if gender == "Female" else 0]
        except Exception:
            style = tier
        article = "An" if style[:1].lower() in "aeiou" else "A"
        return f"{article} {style.lower()}"
    if is_noble:
        noun = ("noble lady" if gender == "Female"
                else "noble gentleman" if gender == "Male" else "noble")
        return f"A {noun}"
    d = descriptor(roles)
    if d != "A stranger":
        return d
    if gender in ("Male", "Female"):
        young = age is not None and age < 16
        old = age is not None and age >= 60
        if gender == "Male":
            noun = "boy" if young else ("old man" if old else "man")
        else:
            noun = "girl" if young else ("old woman" if old else "woman")
        article = "An" if noun[:1] in "aeiou" else "A"
        return f"{article} {noun}"
    return d


def perceived_npc(conn, viewer_id, cid, name, *, roles=None, gender=None,
                  age=None, known=None, fam_ids=None, is_noble=False,
                  titles=None):
    """Resolve what the viewer may call this character.

    Returns {"known": bool, "name": str}. Single lookups leave `known`
    None (one KNOWS_NAME query); roster loops pass `known=` from a
    named_set() batch so per-row cost stays zero — the fog memory's
    /api/room warning stands. Pass gender/age where the caller's eyes are
    close enough to judge ('A girl'), omit for across-the-street lists.
    is_noble/titles let the descriptor read station off the regalia
    ('A countess') without leaking the name."""
    if known is None:
        known = (viewer_id == cid
                 or (fam_ids is not None and cid in fam_ids)
                 or knows_name(conn, viewer_id, cid))
    if known and viewer_id != cid and (viewer_id, cid) in _MASKS:
        known = False           # an unseen biter (V9)
    if known:
        return {"known": True, "name": name}
    return {"known": False,
            "name": stranger_descriptor(roles, gender, age,
                                        is_noble=is_noble, titles=titles)}


# ---------------------------------------------------------------------------
# Narration masking — the narrator must not out-know the player. The system
# prompt makes every stage direction third person and self-naming ('*Agnes
# wipes her hands*'), so the action channel ALWAYS carries true names; these
# rewrite a stranger's name to their descriptor before the text is shown.
# Spoken words are left alone — a name said aloud was taught by the turn
# scan before payloads were built, so it is already known by display time.
# ---------------------------------------------------------------------------

def _sub_names(text, strangers, spans_only=False):
    """Pure text pass: strangers = [(full_name, descriptor)] with descriptors
    as stranger_descriptor() gives them ('A noble lady'). spans_only=True
    touches only *asterisked beats* — the narration hiding inside a speech
    string — and leaves the quoted words alone."""
    if not text or not strangers:
        return text
    subs = []
    for full, label in strangers:
        pat = _name_pattern(full)
        if not pat:
            continue
        low = (label or "a stranger").strip()
        low = low[0].lower() + low[1:]
        for art in ("an ", "a "):
            if low.startswith(art):
                low = "the " + low[len(art):]
                break
        subs.append((pat, low))
    if not subs:
        return text

    def _apply(seg):
        for pat, mid in subs:
            seg = pat.sub(mid, seg)
        return seg

    if spans_only:
        out = re.sub(r"\*[^*\n]*\*", lambda m: _apply(m.group(0)), text)
    else:
        out = _apply(text)
    # A swapped-in descriptor at a sentence head keeps the prose shape.
    return re.sub(r"(^|[.!?]\s+|\*)the ",
                  lambda m: m.group(1) + "The ", out)


def mask_names_in_text(conn, viewer_id, text, characters, spans_only=False):
    """Rewrite the names of co-present souls the viewer cannot name into
    their stranger descriptors. Fail-open like knows_name: a broken lookup
    shows the pre-feature game rather than hiding everyone."""
    if not text or not viewer_id:
        return text
    known = named_set(conn, viewer_id)
    if known is None:
        return text
    # Shapes in the dark first: a name the viewer KNOWS is still hidden when
    # he cannot see whose it is (see _SHAPE_HOOKS).
    shapes = _shapes_for(conn, viewer_id) if _SHAPE_HOOKS else {}
    strangers = []
    for c in characters or []:
        cid = c.get("id")
        if cid and cid != viewer_id and cid in shapes:
            strangers.append((c.get("name") or "", shapes[cid]))
            continue
        if not cid or cid == viewer_id or cid in known:
            continue
        strangers.append((c.get("name") or "",
                          stranger_descriptor(c.get("roles"), c.get("gender"),
                                              c.get("age"),
                                              is_noble=bool(c.get("is_noble")),
                                              titles=c.get("titles"))))
    return _sub_names(text, strangers, spans_only=spans_only)


# ---------------------------------------------------------------------------
# Reverse recognition — what an NPC perceives of the player.
# ---------------------------------------------------------------------------

def recognises(conn, viewer_cid, cid):
    """Would the viewer KNOW this soul by voice alone? Face and name both —
    the test perceived_player makes in the other direction (knows_name AND
    HAS_MET). The room roster's family clause (kin are met and named) rides
    along: a man knows his own wife's voice whatever the graph forgot."""
    if not viewer_cid or not cid:
        return False
    if viewer_cid == cid:
        return True
    if (viewer_cid, cid) in _MASKS:
        return False
    if knows_name(conn, viewer_cid, cid) and _has_met(conn, viewer_cid, cid):
        return True
    try:
        from db import bulk_reads
        return cid in bulk_reads.family_set(conn, viewer_cid, [cid])
    except Exception:
        return False


def _has_met(conn, a, b):
    try:
        return bool(_one(conn,
                         "MATCH (a:Character {id: $a})-[r:HAS_MET]-(b:Character {id: $b}) "
                         "RETURN r LIMIT 1", {"a": a, "b": b}))
    except Exception:
        return True


# Service recognition — a servant knows the lord whose bread they eat.
# HAS_MET is deliberately NOT seeded for placeholder staff (an undirected
# edge would flip every player-side met gate: portraits queued for UUID
# souls, bodies unveiled, dossiers opened), so without this a placeholder
# handmaid greeted her own Duke as "a man in plum clothes — a stranger".
# Membership moves only when staff are hired or die: a short TTL cache
# keeps the graph probe out of the hot bid loop.
_SERVICE_CACHE = {"t": 0.0, "pid": None, "cids": frozenset()}
_SERVICE_TTL = 60.0


def _serves_this_lord(conn, npc_cid, pid):
    import time as _time
    c = _SERVICE_CACHE
    if c["pid"] != pid or _time.monotonic() - c["t"] > _SERVICE_TTL:
        cids = set()
        try:
            fort = _one(conn,
                        "MATCH (c:Character {id: $p})-[:HOLDS_TITLE]->(:TitleNode)"
                        "-[:CAPITAL_LOCATION]->(cap:LocationNode)-[:CONTAINS]->(f:LocationNode) "
                        "WHERE f.type = 'Fortification' RETURN f.id LIMIT 1",
                        {"p": pid})
            if fort:
                # SLEEPS_AT, not LOCATED_IN: where they LIVE, not where
                # their feet happen to stand this minute. Two explicit
                # depths plus the bare-fort fallback, the
                # ensure_household_names pattern (Kuzu zero-hop is
                # unreliable).
                for q in (
                        "MATCH (f:LocationNode {id: $f})-[:CONTAINS*1..2]->"
                        "(r:LocationNode)<-[:SLEEPS_AT]-(c:Character) "
                        "WHERE 'Household' IN c.roles "
                        "AND coalesce(c.is_dead, false) = false "
                        "RETURN DISTINCT c.id",
                        "MATCH (c:Character)-[:LOCATED_IN]->"
                        "(f:LocationNode {id: $f}) "
                        "WHERE 'Household' IN c.roles "
                        "AND coalesce(c.is_dead, false) = false "
                        "RETURN DISTINCT c.id"):
                    for (cid,) in _rows(conn, q, {"f": fort[0]}):
                        cids.add(cid)
        except Exception:
            return npc_cid in c["cids"]  # stale beats wrong-way-closed
        _SERVICE_CACHE.update(t=_time.monotonic(), pid=pid,
                              cids=frozenset(cids))
    return npc_cid in _SERVICE_CACHE["cids"]


def perceived_player(conn, npc_cid, player):
    """How this NPC perceives the player, for prompt building.
    Returns {"known": bool, "label": str, "name": str, "station": str}.
    Face and name together beat any disguise; without them, the clothes do
    the talking.

    AN UNSEEN SOUL (db/unseen.py — one answering through a closed door)
    sees neither face nor clothes: until it has HEARD the player speak in
    this exchange it cannot tell who he is at all (`unseen: True`). Once it
    has, the ordinary gate below decides, as for anyone."""
    try:
        from db import unseen as _unseen
        # `sighted` (WP5): the door stood open between them in this exchange
        # — she has seen him, and a shut door does not unsee him.
        if _unseen.is_unseen(npc_cid) and not _unseen.player_heard_by(npc_cid) \
                and not _unseen.heard_state(npc_cid).get("sighted"):
            return {"known": False, "unseen": True,
                    "label": _unseen.UNSEEN_PLAYER_LABEL,
                    "name": _unseen.UNSEEN_PLAYER_NAME,
                    "station": "commoner"}
    except Exception:
        pass
    known = (knows_name(conn, npc_cid, player["id"])
             and _has_met(conn, npc_cid, player["id"]))
    if (npc_cid, player["id"]) in _VOICED:
        known = True    # V9: known by his voice in a bite's talk
    if not known and (npc_cid, player["id"]) not in _MASKS             and _serves_this_lord(conn, npc_cid, player["id"]):
        known = True  # no disguise fools your own household
    if known:
        return {"known": True,
                "label": f"{player['name']} ({player.get('role_desc', 'a noble')})",
                "name": player["name"],
                "station": "noble"}
    # Heard through the shut door, but not a voice she knows: the clothes
    # below are no more visible to her than his face was.
    try:
        from db import unseen as _unseen_v
        if _unseen_v.is_unseen(npc_cid) \
                and not _unseen_v.heard_state(npc_cid).get("sighted"):
            return {"known": False, "voice_only": True,
                    "label": _unseen_v.VOICE_ONLY_LABEL,
                    "name": _unseen_v.VOICE_ONLY_NAME,
                    "station": "commoner"}
    except Exception:
        pass
    try:
        from db import sneak_state
        descriptor = sneak_state.apparent_descriptor(conn, player["id"])
    except Exception:
        descriptor = "a stranger"
    station = "commoner"
    try:
        from db import outfit_store
        rec = outfit_store.get_outfit(conn, player["id"])
        if rec and rec.get("station"):
            station = rec["station"]
        # GOING PLAINLY (Living Inn): a stranger has only the cloth to go on,
        # so the lord's OWN plain riding set reads as what it is. get_outfit
        # keeps a soul's recorded station for their own garments (clothes-values
        # phase 2, right for the household's view and the wisp); a stranger's
        # eye reads the claimed station of what is worn. Finery still reads
        # noble; stolen rags already read commoner through get_outfit.
        if rec and rec.get("worn"):
            from db import outfit_values as _ov_pp
            station = _ov_pp.claimed_station(rec["worn"], default=station) or station
    except Exception:
        pass
    return {"known": False,
            "label": f"{descriptor} — a stranger whose name you do not know",
            "name": descriptor,
            "station": station}


def witness_view_of_turns(conn, viewer_cid, player, turns):
    """A witness's transcript, labeled by what THAT witness's eyes knew.

    witnessed_history records player['name'] verbatim, so an unknowing
    bystander's memory used to OUT-KNOW their own eyes ('Duke Angus spoke
    to the Lady...') while the live react lanes honestly wrote 'a man in
    plum clothes' — and the summarizer wove the mixed labels into nonsense
    (the handmaid who told the Duke about 'the Duke' in the third person).
    A witness who recognizes the player keeps the true name; one who does
    not gets the apparent descriptor, on the speaker label AND inside the
    narration beats. Spoken words are untouched for NPC names (a name said
    aloud taught the room), but the player's name is swapped everywhere —
    nobody ever spoke it, the transcript machinery stamped it."""
    if not turns or not player or not viewer_cid:
        return turns
    try:
        pp = perceived_player(conn, viewer_cid, player)
    except Exception:
        return turns
    if pp.get("known"):
        return turns
    seen_as = (pp.get("name") or "a stranger").strip() or "a stranger"
    label = seen_as[0].upper() + seen_as[1:]
    pname = player.get("name") or ""
    out = []
    from db import when as _when
    for speaker, text in turns:
        if speaker == pname:
            speaker = label
        # `carry` keeps the line's stamp through the swap (db/when.py): the
        # verbatim record written from this view keeps each line's hour.
        out.append((speaker,
                    _when.carry(text, _sub_names(text or "",
                                                 [(pname, seen_as)]))))
    return out
