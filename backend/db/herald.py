"""herald.py - the herald: a household OFFICE whose work is to cry a matter aloud
(deed-reactions P5; plans/deed-reactions.md section 9).

THE OFFICE. A herald is a grown soul of a ruler's household who carries the role
"Herald". WHOSE herald he is lives in the diplomacy_state blob under key
"herald" ({"of": {lord_cid: herald_cid}}), NEVER in `serves_cid`: across the
codebase "the soul whose serves_cid is the lord" means his PAGE / handmaid
(household_roles, household_generator.page_of, the death hand-over, titles), so a
herald seated that way would become the lord's page. One herald to a ruler. He
is billed a monthly wage ONLY while seated (finance_engine). A runtime doctor and
a daily top-up seat one wherever a suitable adult lives at court; `appoint` is
the lord's own pick. A dead or departed lord's / herald's map entry is cleaned up
by the doctor (`_prune_map`).

NOT A COURIER. household_generator.ROLE_SYNONYMS reads a "herald" as a courier,
so the candidates rank a courtier, then a household knight, then others ahead of
a courier, and never take a fort's ONLY courier; the post (post_engine
`_travelling`) treats a herald riding a cry as away, so it never picks him as a
rider or a round-walker; and `_free` refuses a herald away on a post run or a
noble journey.

THE CRY. `proclaim` sends the herald to a place with a deed. He rides on the
diplomacy courier spine (kind 'herald_cry', locator 'place', db/diplomacy.py): the
pending cry is an instrument in GameState.diplomacy_state, so it survives a
save/reload; the fuse is `diplomacy.courier_days` (a place in his own hall - a
room or building of the fort he stands in included - is immediate). On ARRIVAL he
declares: every living soul in the place - every room and building it CONTAINS -
learns the deed through `deeds.learn(..., 'moot')`, which is the ONE door (a
'moot' soul reacts). The cheat the user asked for: he is heard in every room.
Souls away (on the road, a post run, a war host, a shire sitting) are not there to
hear. The cry LAPSES if the herald is dead, held, unseated or his lord is dead.

# LATER: the herald is an abstract errand like an envoy - he is not walked
# through the rooms by the feet lanes, he is simply "at the place" on arrival.

THE LINE. One model call on the ambient slot when he declares, only when the lord
is present to hear it (a line nobody sees is not worth the slot). The model's
words or none: a failed call shows nothing and the souls still learn the deed
(NO CANNED VOICE). A line due while the slot is busy waits as ONE pending line and
is offered again on the next pulse (`retry_pending`), dropped after a few tries.

OTHER RULERS' HERALDS. `daily_pass` has every NPC ruler's herald cry the public
news of his house at his own seat - only what the RULER himself knows or is a
party to; a birth only for his own child.
"""
import collections
import datetime
import json
import os

from db import household_roles as hr
from db import diplomacy as dp

HERALD_ROLE = "Herald"
KIND = "herald_cry"
CAP_SOULS = 120                  # one cry is heard by at most this many
LINE_MAX = 300
TOPUP_PER_DAY = 12               # courts seated per daily pass (the boot doctor seats all)
NPC_CRIES_PER_DAY = 12           # all rulers together, a quiet realm's few
DONE_KEEP = 400
RECHECK_DAYS = 30                # a court with no candidate is looked at again after this
CATCHUP_DAYS = 30                # an NPC pass after a time skip looks back at most this far
CATCHUP_ROUNDS = 5               # ... and lets a ruler cry at most this many of them
PLACE_TYPES = ("Fortification", "Fort", "Settlement", "Village")
LINE_TRIES = 6                   # a line due while the slot is busy is offered this often
ARRIVAL_KINDS = ("player", "noble", "envoy", "guest", "seeker")
CRY_QUEUE_MAX = 16
HEARD_CRIES_MAX = 8

# The families a ruler's herald cries by himself (plan 9): statecraft, bond, life.
PROCLAIM_KINDS = (
    "declared_war", "alliance_formed", "alliance_broken", "succession",
    "title_transfer", "betrothal", "wedding", "birth",
    "death_natural", "death_childbirth", "death_war", "knighting",
)

# Tests stub the model here (a client object) and run the line inline.
CLIENT_OVERRIDE = None
SYNC_LINES = False
REQUESTS = []                    # every model request made (probe reads it)
_PENDING = {"job": None, "tries": 0}     # ONE line waiting for the background slot
_CRY_QUEUE = collections.deque(maxlen=CRY_QUEUE_MAX)      # [{"job": fn, "tries": int}]
_HEARD_CRIES = collections.deque(maxlen=HEARD_CRIES_MAX)  # castle-wide cries for [[OPUS UI]]
_FORT_NODES = {}                 # fort_id -> frozenset(place_nodes) for pop_heard_cries

_rows = hr._rows
_one = hr._one


# ----------------------------------------------------------------- the store

def _hblob(st):
    h = st.get("herald")
    if not isinstance(h, dict):
        h = {}
    if not isinstance(h.get("done"), list):
        h["done"] = []
    if not isinstance(h.get("cried"), dict):
        h["cried"] = {}
    if not isinstance(h.get("of"), dict):
        h["of"] = {}
    if not isinstance(h.get("skip"), dict):
        h["skip"] = {}
    st["herald"] = h
    return h


def _map(conn):
    """{lord_cid: herald_cid} - the ONE record of whose herald is whose."""
    return dict(_hblob(dp.load_state(conn))["of"])


def _edit(conn, fn):
    """Apply `fn(blob)` to the FRESHEST state's herald blob and save it (a cry
    may have sealed or arrived instruments since anyone loaded theirs)."""
    st = dp.load_state(conn)
    out = fn(_hblob(st))
    dp.save_state(conn, st)
    return out


def _alive_where():
    return "coalesce(c.is_dead, false) = false"


def _living_with_role(conn, cids):
    ids = sorted({c for c in cids if c})
    if not ids:
        return set()
    return {r[0] for r in _rows(
        conn, f"MATCH (c:Character) WHERE c.id IN $ids AND {_alive_where()} "
              "AND $role IN c.roles RETURN c.id", {"ids": ids, "role": HERALD_ROLE})}


def _alive(conn, cid):
    return bool(cid) and bool(_one(
        conn, f"MATCH (c:Character {{id: $c}}) WHERE {_alive_where()} RETURN c.id",
        {"c": cid}))


# ----------------------------------------------------------------- the office

def herald_of(conn, ruler_cid):
    """The living herald seated at `ruler_cid`'s court, or None."""
    if not ruler_cid:
        return None
    hid = _map(conn).get(ruler_cid)
    if not hid or hid not in _living_with_role(conn, [hid]):
        return None
    return hid


def seat_wage(conn, ruler_cid):
    """The monthly wage this household owes for its herald (0 when none sits)."""
    from db import finance_model as fm
    return int(fm.HERALD_WAGE) if herald_of(conn, ruler_cid) else 0


def _title_holders(conn):
    return {r[0] for r in _rows(
        conn, "MATCH (c:Character)-[:HOLDS_TITLE]->(:TitleNode) RETURN DISTINCT c.id")}


def _living_rulers(conn):
    return [r[0] for r in _rows(
        conn, "MATCH (c:Character)-[:HOLDS_TITLE]->(:TitleNode) "
              f"WHERE {_alive_where()} RETURN DISTINCT c.id ORDER BY c.id")]


def _ctx(conn, rulers=None):
    """The per-pass constants `candidates` would otherwise re-read per court."""
    try:
        envoys = set(dp.envoy_cids(conn))
    except Exception:
        envoys = set()
    rulers = list(rulers) if rulers is not None else _living_rulers(conn)
    return {"envoys": envoys, "today": hr._game_date(conn),
            "seed": hr._world_seed(conn), "rulers": set(rulers),
            "holders": set(rulers) | _title_holders(conn), "map": _map(conn)}


def candidates(conn, ruler_cid, strict=False, ctx=None):
    """The grown souls of `ruler_cid`'s household who could be his herald:
    [{"cid", "name", "key", "rank"}], best first. Never an officer, a clergyman,
    the lord's own kin, one who already has a service post, a landed man, a
    prisoner, an envoy or another lord's herald. Ranked: an orphaned herald, a
    courtier, a household knight, others, and a courier LAST - and a fort's only
    courier never (the post needs him; ROLE_SYNONYMS reads a herald as a courier).
    `strict` (the doctor's pick) keeps only the first, second, third and last."""
    fort = hr.fort_of(conn, ruler_cid)
    if not fort:
        return []
    from db import ages
    from db import dungeon
    from db.household_generator import role_key_of
    res = hr._fort_resident_ids(conn, fort)
    res.discard(ruler_cid)
    cmap = hr._char_map(conn, res)
    fam = hr._lord_family_ids(conn, ruler_cid)
    ctx = ctx if ctx is not None else _ctx(conn)
    holders, envoys = ctx["holders"], ctx["envoys"]
    today, seed = ctx["today"], ctx["seed"]
    served_by = {h: l for l, h in ctx["map"].items()}
    held = dungeon.prisoner_cids(conn, res)
    try:
        from db import seekers
        seek_ids = {v.get("leader") for v in seekers._load_visits(conn)
                    if seekers.is_seek_visit(v) and v.get("leader")}
    except Exception:
        seek_ids = set()
    couriers = sum(1 for ch in cmap.values()
                   if not ch["dead"] and role_key_of(ch["roles"]) == "courier")
    out = []
    for cid in sorted(res):
        if strict and cid in seek_ids:
            continue
        ch = cmap.get(cid)
        if not ch or ch["dead"] or cid in fam or cid in holders or cid in held \
                or cid in envoys:
            continue
        roles = ch["roles"]
        if "Player" in roles or hr._is_officer_char(ch) or hr._is_chaplain(roles):
            continue
        if any(r in hr.SERVICE_TITLES for r in roles):
            continue
        if ages.is_minor(hr._age_on(ch["dob"], today)):
            continue
        key = role_key_of(roles)
        if HERALD_ROLE in roles:
            # an orphaned herald (his lord died / went) is the first pick; one
            # who still serves a living lord is that lord's man
            other = served_by.get(cid)
            if other and other != ruler_cid and other in ctx["rulers"]:
                continue
            rank = 0
        elif key == "courier":
            if couriers < 2:
                continue                  # the fort's only courier keeps the post
            rank = 8
        else:
            rank = {"courtier": 1, "household_knight": 2}.get(key, 5)
        if strict and rank not in (0, 1, 2, 8):
            continue
        cand = {"cid": cid, "name": ch["name"], "key": key or "",
                "rank": rank,
                "_tie": hr._keyed_u32(seed, "herald", ruler_cid, cid)}
        if not strict and cid in seek_ids:
            cand["seeking_service"] = True
        out.append(cand)
    out.sort(key=lambda d: (d["rank"], d["_tie"], d["cid"]))
    for d in out:
        d.pop("_tie", None)
    return out


def _set_roles(conn, cid, roles):
    conn.execute("MATCH (c:Character {id: $id}) SET c.roles = $r",
                 {"id": cid, "r": list(roles)})


def seat(conn, ruler_cid, cid):
    """Seat `cid` as `ruler_cid`'s herald (replacing the sitting one). The ONE
    writer of the office. Returns True when it changed anything."""
    try:
        from db import seekers
        seekers.taken_on(conn, ruler_cid, cid)
    except Exception as exc:
        print(f"[herald] seeker take-on skipped for {cid}: {exc}")
    row = _one(conn, "MATCH (c:Character {id: $id}) RETURN c.roles", {"id": cid})
    if not row:
        return False
    old = _map(conn).get(ruler_cid)
    changed = False
    if old and old != cid:
        changed = unseat(conn, ruler_cid, old) or changed
    roles = list(row[0] or [])
    if HERALD_ROLE not in roles:
        if "Resident" not in roles:
            roles.insert(0, "Resident")
        roles.append(HERALD_ROLE)
        _set_roles(conn, cid, roles)
        changed = True

    def put(b):
        # one lord to a herald: strike him from any other lord's court
        was = dict(b["of"])
        for k in [k for k, v in b["of"].items() if v == cid and k != ruler_cid]:
            del b["of"][k]
        b["of"][ruler_cid] = cid
        b["skip"].pop(ruler_cid, None)
        return was != b["of"]
    return bool(_edit(conn, put)) or changed


def unseat(conn, ruler_cid, cid):
    """Take the office from `cid` (roles and map entry). True when anything changed."""
    row = _one(conn, "MATCH (c:Character {id: $id}) RETURN c.roles", {"id": cid})
    changed = False
    if row and HERALD_ROLE in (row[0] or []):
        roles = [r for r in (row[0] or []) if r != HERALD_ROLE]
        _set_roles(conn, cid, roles or ["Resident"])
        changed = True

    def drop(b):
        gone = [k for k, v in b["of"].items() if v == cid and k == ruler_cid]
        for k in gone:
            del b["of"][k]
        return bool(gone)
    return bool(_edit(conn, drop)) or changed


def _prune_map(conn, rulers):
    """Forget a dead or departed lord's herald and a dead or unseated herald.
    One read of the blob and one query when nothing needs doing."""
    st = dp.load_state(conn)
    of = _hblob(st)["of"]
    if not of:
        return 0
    alive = _living_with_role(conn, of.values())
    rset = set(rulers)
    bad = [l for l, h in of.items() if l not in rset or h not in alive]
    if not bad:
        return 0

    def drop(b):
        for l in bad:
            b["of"].pop(l, None)
    _edit(conn, drop)
    return len(bad)


def ensure_heralds(conn, cap=None):
    """Seat a herald at every ruler's court that has none and a suitable adult.
    Idempotent and cheap when nothing is missing (the blob and two queries); a
    court with no candidate is looked at again only every RECHECK_DAYS. Returns
    the number seated. The boot doctor passes no cap; the daily top-up caps."""
    rulers = _living_rulers(conn)
    if not rulers:
        return 0
    try:
        _prune_map(conn, rulers)
    except Exception as exc:
        print(f"[herald] map not pruned: {exc}")
    st = dp.load_state(conn)
    b = _hblob(st)
    have = {l for l, h in b["of"].items()
            if h in _living_with_role(conn, b["of"].values())}
    today = dp._today(conn)
    pid = dp.player_id(conn)
    todo = [r for r in rulers if r != pid and r not in have
            and today - int(b["skip"].get(r) or -10 ** 6) >= RECHECK_DAYS]
    if not todo:
        return 0
    ctx = _ctx(conn, rulers)
    n = 0
    nobody = []
    for r in todo:
        if cap is not None and n >= cap:
            break
        try:
            cands = candidates(conn, r, strict=True, ctx=ctx)
        except Exception as exc:
            print(f"[herald] candidates for {r} skipped: {exc}")
            continue
        if cands and seat(conn, r, cands[0]["cid"]):
            n += 1
            ctx["map"][r] = cands[0]["cid"]
        elif not cands:
            nobody.append(r)
    if nobody:
        def remember(b2):
            for r in nobody:
                b2["skip"][r] = today
        _edit(conn, remember)
    return n


# ------------------------------------------------------------------ the cry

def _children_map(conn):
    ch = {}
    for p, c in _rows(conn, "MATCH (p:LocationNode)-[:CONTAINS]->(c:LocationNode) "
                            "RETURN p.id, c.id"):
        ch.setdefault(p, []).append(c)
    return ch


def place_nodes(conn, place_id, children=None):
    """`place_id` and every node it CONTAINS, any depth (a Python walk: CONTAINS
    nests, LOCATED_IN does not)."""
    children = children if children is not None else _children_map(conn)
    seen, stack = set(), [place_id]
    while stack:
        n = stack.pop()
        if n in seen:
            continue
        seen.add(n)
        stack.extend(children.get(n, ()))
    return seen


def _enclosing(conn, node_id):
    """The Fortification / Settlement / Village a room or building stands in
    (the node itself when it is one, or when nothing encloses it)."""
    cur = node_id
    for _ in range(5):
        row = _one(conn, "MATCH (l:LocationNode {id: $l}) RETURN l.type", {"l": cur})
        if not row:
            return node_id
        if row[0] in PLACE_TYPES:
            return cur
        up = _one(conn, "MATCH (p:LocationNode)-[:CONTAINS]->(l:LocationNode {id: $l}) "
                        "RETURN p.id ORDER BY p.id LIMIT 1", {"l": cur})
        if not up:
            return node_id
        cur = up[0]
    return node_id


def _live_locations():
    try:
        import tick_engine
        fn = getattr(tick_engine, "_get_locations", None)
        return dict(fn() or {}) if fn else {}
    except Exception:
        return {}


def away_set(conn, at_fort=None):
    """Souls who are not where their LOCATED_IN says: on the road or a post run
    or a noble journey (noble_travel), in a war host (war_engine) or away at a
    shire sitting (shire_session). They cannot hear a cry, ride one, or be sent."""
    out = set()
    try:
        from db import noble_travel
        out |= set(noble_travel.away_cids(conn, at_fort=at_fort) or [])
    except Exception as exc:
        print(f"[herald] noble away unread: {exc}")
    try:
        from db import war_engine
        out |= set(war_engine.away_cids(conn) or [])
    except Exception as exc:
        print(f"[herald] host away unread: {exc}")
    try:
        from db import shire_session
        out |= set(shire_session.away_cids(conn) or [])
    except Exception as exc:
        print(f"[herald] shire away unread: {exc}")
    out.discard(None)
    out.discard("")
    return out


def souls_in(conn, nodes, live=None, away=None):
    """Living souls standing in any of `nodes`: the graph's LOCATED_IN merged with
    the live map (the live map is the truth for anyone it names). Never an infant
    and never a soul who is away (road, post run, host, shire sitting)."""
    live = live if live is not None else _live_locations()
    away = away if away is not None else away_set(conn)
    ids = sorted(nodes)
    found = set()
    for i in range(0, len(ids), 400):
        found |= {r[0] for r in _rows(
            conn, "MATCH (c:Character)-[:LOCATED_IN]->(l:LocationNode) "
                  f"WHERE l.id IN $ids AND {_alive_where()} RETURN DISTINCT c.id",
            {"ids": ids[i:i + 400]})}
    for cid in list(found):
        loc = live.get(cid)
        if loc and loc not in nodes:
            found.discard(cid)
    for cid, loc in live.items():
        if loc in nodes:
            found.add(cid)
    found -= away
    if not found:
        return []
    from db import ages
    today = hr._game_date(conn)
    out = []
    got = sorted(found)
    for i in range(0, len(got), 400):
        for cid, dob in _rows(
                conn, f"MATCH (c:Character) WHERE c.id IN $ids AND {_alive_where()} "
                      "RETURN c.id, c.dob", {"ids": got[i:i + 400]}):
            if ages.is_infant(hr._age_on(dob, today)):
                continue
            out.append(cid)
    return sorted(out)


def _name_of(conn, cid):
    row = _one(conn, "MATCH (c:Character {id: $c}) RETURN c.name", {"c": cid})
    return (row[0] if row and row[0] else "") or ""


# A viewer id no soul has: it makes deed_record.render() tell a SECRET deed (its
# gate wants a truthy viewer) without ever turning any name into "you".
_ANY_TELLER = "\0herald"


def _facts(conn, lord_cid, deed_id):
    """The deed's record line(s) as the house tells them (public record); a deed
    the house keeps secret - which the lord chose to cry - is told as he knows it
    (names as HE knows them, third person). deed_record's gating for everyone else
    is untouched."""
    from db import deed_record, deeds
    lines = deed_record.lines(conn, None, [deed_id], as_you=False)
    if not lines and lord_cid:
        try:
            ds = deed_record._rows_for(conn, [deed_id])
            inv = deeds.cast_bulk(conn, [d["id"] for d in ds])
            nm = deed_record._namer_for(conn, lord_cid, inv)
            lines = [deed_record.render(d, inv.get(d["id"], []), nm, _ANY_TELLER,
                                        secret_ok=True) for d in ds]
        except Exception as exc:
            print(f"[herald] secret deed not rendered: {exc}")
    return [ln for ln in lines if ln]


_SYSTEM = (
    "You are {herald_name}, herald to {lord_name}. You stand in {place_name} and cry "
    "the news aloud so that everyone there hears it. Speak as a herald in a public "
    "place: plain, loud, formal words, in one or two sentences. Say only what the "
    "facts below say; add no names, numbers, places or events that are not in them. "
    "Reply with JSON only: {{\"line\": \"<what you cry>\"}}.")
_USER = "THE NEWS YOU ARE SENT TO CRY:\n{facts}"


def _ask(client, snap):
    """One short completion on the background slot: the line, or None."""
    REQUESTS.append(dict(snap))
    system = _SYSTEM.format(herald_name=snap["herald"], lord_name=snap["lord"],
                            place_name=snap["place"])
    user = _USER.format(facts=snap["facts"])
    try:
        resp = client.chat.completions.create(
            model="default", max_tokens=200, temperature=0.7, timeout=40.0,
            response_format={"type": "json_object"},
            messages=[{"role": "system", "content": system},
                      {"role": "user", "content": user}],
            extra_body={"thinking_budget_tokens": 0})
        raw = (resp.choices[0].message.content or "").strip()
        start, end = raw.find("{"), raw.rfind("}")
        data = json.loads(raw[start:end + 1]) if start >= 0 else {}
        line = " ".join(str(data.get("line") or "").split())
        from db import when as _when
        line = _when.strip_copied_stamp(line).strip().strip('"').strip()
        return line[:LINE_MAX] or None
    except Exception as exc:
        print(f"[herald] model call failed: {exc}")
        return None


def _client():
    if CLIENT_OVERRIDE is not None:
        return CLIENT_OVERRIDE
    if os.environ.get("SOVEREIGN_NO_LLM") == "1":
        return None
    try:
        import mainref
        m = mainref.live_main()
        return getattr(m, "ai_client", None) if m else None
    except Exception:
        return None


def _make_job(client, snap, nodes, pid, herald_cid, shown):
    def job(_evs=None):
        text = _ask(client, snap)
        if not text:
            return
        here = _live_locations().get(pid)
        if here is not None and here not in nodes:
            return                      # he walked out before it landed
        from db import npc_scene
        # P6: the client shows this as a bubble over the herald's wisp only when
        # he is on the player's floor; a cry heard from another room needs the
        # orchestrator's UI work (the herald's line must still read as spoken).
        npc_scene.show_line("herald", herald_cid, shown, text)
    return job


def _start(job):
    if SYNC_LINES:
        job()
        return True
    import tick_engine
    return bool(tick_engine.queue_background(job))


def _sync_pending():
    if _CRY_QUEUE:
        _PENDING["job"] = _CRY_QUEUE[0]["job"]
        _PENDING["tries"] = _CRY_QUEUE[0]["tries"]
    else:
        _PENDING["job"] = None
        _PENDING["tries"] = 0


def _enqueue_job(job):
    if _start(job):
        return True
    _CRY_QUEUE.append({"job": job, "tries": 0})
    _sync_pending()
    return False


def _queue_line(conn, herald_cid, lord_cid, place_id, deed_id, nodes, pid):
    """Ask the model for the cry (once) and show it to the lord if he is still
    there when it lands. No model, no facts, no line. The lord on the road hears
    nothing. A busy slot queues pending lines FIFO (`retry_pending`)."""
    client = _client()
    if client is None:
        return False
    if pid in away_set(conn):
        return False                    # he is travelling: nobody is there to hear
    facts = _facts(conn, lord_cid, deed_id)
    if not facts:
        return False
    place = _one(conn, "MATCH (l:LocationNode {id: $l}) RETURN l.name", {"l": place_id})
    shown = dp.label_of(conn, pid, herald_cid)
    snap = {"herald": _name_of(conn, herald_cid) or "the herald",
            "lord": _name_of(conn, lord_cid) or "his lord",
            "place": (place[0] if place and place[0] else "") or "this place",
            "facts": "\n".join(facts)}
    job = _make_job(client, snap, set(nodes), pid, herald_cid, shown)
    return _enqueue_job(job)


def retry_pending():
    """Offer the waiting line(s) to the background slot again (each idle pulse).
    FIFO across _CRY_QUEUE; each head dropped after LINE_TRIES. Returns True when started."""
    if not _CRY_QUEUE and _PENDING["job"] is not None:
        _CRY_QUEUE.append({"job": _PENDING["job"],
                           "tries": int(_PENDING["tries"] or 0)})
    if not _CRY_QUEUE:
        _PENDING["job"], _PENDING["tries"] = None, 0
        return False
    head = _CRY_QUEUE[0]
    head["tries"] = int(head.get("tries") or 0) + 1
    try:
        if _start(head["job"]):
            _CRY_QUEUE.popleft()
            _sync_pending()
            return True
    except Exception as exc:
        print(f"[herald] pending line failed: {exc}")
        _CRY_QUEUE.popleft()
        _sync_pending()
        return False
    if head["tries"] >= LINE_TRIES:
        _CRY_QUEUE.popleft()
    _sync_pending()
    return False


def declare(conn, herald_cid, lord_cid, deed_id, place_id, minute, line=True):
    """The herald cries `deed_id` at `place_id`: every soul in it learns the
    deed by 'moot'. Returns {"learned", "heard", "player_heard"}."""
    from db import deeds
    out = {"learned": 0, "heard": 0, "player_heard": False}
    nodes = place_nodes(conn, place_id)
    away = away_set(conn, at_fort=_enclosing(conn, place_id))
    souls = souls_in(conn, nodes, away=away)
    pid = dp.player_id(conn)
    if pid in souls:
        souls.remove(pid)
        souls.insert(0, pid)            # the cap never drops the lord
        out["player_heard"] = True
    souls = souls[:CAP_SOULS]
    out["heard"] = len(souls)
    # one read: who already knows (learn() would only say False after its own reads)
    knew = {r[0] for r in _rows(
        conn, "MATCH (c:Character)-[:KNOWS_DEED]->(d:Deed {id: $d}) WHERE c.id IN $ids "
              "RETURN c.id", {"d": deed_id, "ids": souls})} if souls else set()
    for cid in souls:
        if cid in knew:
            continue
        try:
            if deeds.learn(conn, cid, deed_id, "moot", minute, queue=False):
                out["learned"] += 1
        except Exception as exc:
            print(f"[herald] {cid} did not take in {deed_id}: {exc}")
    if line and out["player_heard"]:
        try:
            _queue_line(conn, herald_cid, lord_cid, place_id, deed_id, nodes, pid)
        except Exception as exc:
            print(f"[herald] line not queued: {exc}")
    return out


# ------------------------------------------------------------ the instrument

def _lapse(inst, day, why):
    """The cry goes no further (the way diplomacy voids its other instruments)."""
    inst["state"] = "void"
    inst["void_why"] = why
    inst["answered_day"] = int(day)
    return []


def _arrive(conn, inst, day):
    """The herald reaches the place and cries. A herald dead on the road, held,
    unseated - or whose lord is dead - cries nothing."""
    p = inst.get("payload") or {}
    hid = inst.get("from_cid") or ""
    lord = p.get("lord_cid") or ""
    if not p.get("deed_id") or not p.get("place_id"):
        return _lapse(inst, day, "herald_lost")
    if not _alive(conn, hid):
        return _lapse(inst, day, "herald_lost")
    from db import dungeon
    if dungeon.edge_of(conn, hid):
        return _lapse(inst, day, "herald_held")
    if lord and not _alive(conn, lord):
        return _lapse(inst, day, "lord_dead")
    if lord and _map(conn).get(lord) != hid:
        return _lapse(inst, day, "herald_unseated")
    inst["state"] = "answered"
    inst["answered_day"] = int(day)
    from db import deeds
    res = declare(conn, hid, lord, p["deed_id"], p["place_id"], deeds._now(conn))
    p["heard"] = res["heard"]
    p["learned"] = res["learned"]
    return []


def _narrate(conn, inst):
    p = inst.get("payload") or {}
    return str(p.get("text") or "")


def _locate_place(conn, ident):
    """Where the cry is bound, as a ROUTE: a room or building climbs to the
    fort / town it stands in (a hall's room is the hall)."""
    row = _one(conn, "MATCH (l:LocationNode {id: $l}) RETURN l.id", {"l": ident})
    return _enclosing(conn, row[0]) if row else None


dp.register_kind(KIND, arrive=_arrive, narrate=_narrate)
dp.register_locator("place", _locate_place)


def riding(conn, herald_cid, st=None):
    st = st if st is not None else dp.load_state(conn)
    return [i for i in st["instruments"].values()
            if i.get("kind") == KIND and i.get("state") == "riding"
            and i.get("from_cid") == herald_cid]


def riding_cids(conn):
    """Every herald now out on a cry (the post reads this: not a rider)."""
    st = dp.load_state(conn)
    return {i.get("from_cid") for i in st["instruments"].values()
            if i.get("kind") == KIND and i.get("state") == "riding"}


def _free(conn, herald_cid, away=None):
    """(ok, reason): alive, not a prisoner, not abroad as an envoy, not away on a
    post run or a noble journey."""
    row = _one(conn, "MATCH (c:Character {id: $c}) RETURN coalesce(c.is_dead, false)",
               {"c": herald_cid})
    if not row or row[0]:
        return False, "your herald is dead"
    from db import dungeon
    if dungeon.edge_of(conn, herald_cid):
        return False, "your herald is held prisoner"
    try:
        if herald_cid in dp.envoy_cids(conn):
            return False, "your herald is abroad as an envoy"
    except Exception:
        pass
    if herald_cid in (away if away is not None else away_set(conn)):
        return False, "your herald is away on the road"
    return True, ""


def _herald_at(conn, herald_cid, nodes, target):
    """True when the herald stands within `nodes` already, or in the same hall /
    town as the target (a room or building of the fort he stands in)."""
    live = _live_locations()
    loc = live.get(herald_cid)
    if not loc:
        row = _one(conn, "MATCH (c:Character {id: $c})-[:LOCATED_IN]->(l:LocationNode) "
                         "RETURN l.id ORDER BY l.id", {"c": herald_cid})
        loc = row[0] if row else None
    if loc and loc in nodes:
        return True
    fort = hr.fort_of(conn, herald_cid)
    if fort and fort in nodes:
        return True
    here = _enclosing(conn, loc) if loc else None
    there = _enclosing(conn, target)
    return bool(there and (here == there or fort == there))


# ---------------------------------------------------------- arrival cries

_ARRIVAL_SYSTEM = (
    "You are {crier_name}, herald to {lord_name}. Someone has just come in at the gate of {place_name}, and you cry "
    "their coming aloud so that the whole castle hears it. Speak as a herald announcing a guest: plain, loud, formal "
    "words, in one or two sentences, giving them the name and style the facts below give them. Say only what the "
    "facts say; add no names, titles, numbers, places or reasons that are not in them. If the facts give no name, "
    "cry them as the facts describe them. Reply with JSON only: {{\"line\": \"<what you cry>\"}}."
)

_ARRIVAL_STANDIN_SYSTEM = (
    "You are {crier_name}, {crier_role} in the household of {lord_name}. There is no herald to hand, so it falls to you "
    "to announce aloud, so that the whole castle hears it, that someone has just come in at the gate of {place_name}. "
    "Speak as yourself, in the plain words of your station, in one or two sentences, giving them the name and style "
    "the facts below give them. Say only what the facts say; add no names, titles, numbers, places or reasons that "
    "are not in them. If the facts give no name, describe them as the facts do. Reply with JSON only: "
    "{{\"line\": \"<what you announce>\"}}."
)

_ARRIVAL_USER = "WHO HAS COME, AND WHY:\n{facts}"

_ARRIVAL_TIER_ORDER = {"Baron": 0, "Count": 1, "Duke": 2, "King": 3, "Emperor": 4}


def resolve_crier(conn, fort_id, now_min=None, *, exclude=(), nodes=None,
                  away=None, present=None):
    """Pick `(crier_cid, stand_in, role_label)` at `fort_id` for `now_min`.

    Tier 0 (`stand_in=False`): seated herald of the keep's lord, if home & free.
    Stand-in cascade (`stand_in=True`):
      1. steward -> 2. chamberlain / seneschal -> 3. page / usher
      -> 4. senior adult household servant on duty.
    """
    if not fort_id:
        return (None, False, "")
    place_id = _enclosing(conn, fort_id) or fort_id
    if not place_id:
        return (None, False, "")
    nodes = set(nodes) if nodes is not None else place_nodes(conn, place_id)
    riders = {c for c in riding_cids(conn) if c}
    away_eff = (set(away) if away is not None else away_set(conn, at_fort=place_id)) | riders
    present_set = ((set(present) - riders) if present is not None
                   else set(souls_in(conn, nodes, away=away_eff)))
    ruler_cid = hr.lord_of_keep(conn, place_id)
    excl = {c for c in (exclude or ()) if c}

    if now_min is not None and int(now_min) >= 1440:
        day_date = datetime.date.fromordinal(int(now_min) // 1440)
        hour = (int(now_min) % 1440) // 60
    else:
        import world_clock
        g_date, g_time = world_clock.read_clock(conn)
        day_date = (g_date.date() if hasattr(g_date, "hour") else g_date) or hr._game_date(conn)
        if now_min is not None and 0 < int(now_min) < 1440:
            hour = int(now_min) // 60
        else:
            hour = ((480 if g_time is None else int(g_time)) % 1440) // 60
    day_key = day_date.isoformat()

    # Tier 0: seated herald
    hid = herald_of(conn, ruler_cid) if ruler_cid else None
    live_loc = _live_locations().get(hid) if hid else None
    if (hid and hid not in excl and not riding(conn, hid)
            and _free(conn, hid, away_eff)[0]
            and (live_loc is None or live_loc in nodes)
            and (hid in present_set or _herald_at(conn, hid, nodes, place_id))):
        return (hid, False, "herald")

    # Stand-in pool
    from db import ages, dungeon, schedule_model as sm, seekers
    from db.household_generator import ROLE_CATALOG, role_key_of

    pool = (present_set & hr._fort_resident_ids(conn, place_id)) - excl - riders
    if ruler_cid:
        pool.discard(ruler_cid)
    if not pool:
        return (None, False, "")

    visitors = {
        c
        for v in seekers._load_visits(conn)
        if isinstance(v, dict)
        for c in ([v.get("leader")] + list(v.get("companions") or [])
                  + list(v.get("guards") or []))
        if c
    }
    try:
        held = dungeon.prisoner_cids(conn, pool)
    except Exception:
        held = set()
    try:
        envoys = set(dp.envoy_cids(conn))
    except Exception:
        envoys = set()
    holders = _title_holders(conn)
    fam = hr._lord_family_ids(conn, ruler_cid) if ruler_cid else set()
    blocked = visitors | held | envoys | holders | fam | riders

    cmap = hr._char_map(conn, pool)

    def _duty_sort(cid, ch, key, subrank):
        plan = sm.CASTLE_DAY.get(key)
        on_duty = (not sm._abed(day_key, hour)) and bool(
            plan and plan[0] <= sm._evening(hour) < plan[1]
        )
        awake = sm.castle_activity(key, cid, day_key, hour)[1] != "Asleep"
        duty_tier = 0 if on_duty else (1 if awake else 2)
        return (duty_tier, subrank, hr._eldest_key(ch))

    rungs = ([], [], [], [])
    for cid in sorted(pool):
        if cid in blocked:
            continue
        ch = cmap.get(cid)
        if not ch or ch["dead"] or "Player" in ch["roles"]:
            continue
        if ch["council_of"] and ch["council_of"] != ruler_cid:
            continue
        age = hr._age_on(ch["dob"], day_date)
        if ages.is_small_child(age):
            continue
        raw_roles = [r for r in ch["roles"] if r != HERALD_ROLE]
        key = role_key_of(raw_roles)
        is_usher = any("usher" in str(r).lower() for r in raw_roles)

        if key == "steward":
            sub = 0 if (ruler_cid and ch["council_of"] == ruler_cid) else 1
            rungs[0].append((_duty_sort(cid, ch, key, sub), cid, "steward"))
        elif key in ("chamberlain", "seneschal"):
            sub = 0 if key == "chamberlain" else 1
            rungs[1].append((_duty_sort(cid, ch, key, sub), cid, key))
        elif is_usher or key in ("page", "handmaid"):
            if ruler_cid and ch["serves_cid"] == ruler_cid and key in ("page", "handmaid"):
                sub = 0
            elif is_usher:
                sub = 1
            else:
                sub = 2
            lbl = "usher" if is_usher else (key or "page")
            rungs[2].append((_duty_sort(cid, ch, key, sub), cid, lbl))
        elif ((not ages.is_minor(age))
              and key in ROLE_CATALOG
              and ROLE_CATALOG[key]["rank"] in ("skilled", "low")
              and key not in ("page", "handmaid", "companion", "squire")):
            cat_rank = ROLE_CATALOG[key]["rank"]
            if cat_rank == "skilled" and key in ("butler", "pantler", "keeper_of_linen"):
                sub = 0
            elif cat_rank == "skilled":
                sub = 1
            elif key in ("hall_servant", "porter"):
                sub = 2
            else:
                sub = 3
            lbl = ROLE_CATALOG[key]["title"].lower()
            rungs[3].append((_duty_sort(cid, ch, key, sub), cid, lbl))

    for rung in rungs:
        if rung:
            _, chosen_cid, chosen_label = min(rung, key=lambda item: item[0])
            return (chosen_cid, True, chosen_label)
    return (None, False, "")


def _arrival_room_of(conn, place_id, subject_cid, nodes):
    """A `Room` LocationNode inside `place_id` for `idle_engine._note_sighting`,
    or None on an unmaterialized fort (never a Fortification or Structure)."""
    loc = _live_locations().get(subject_cid)
    if not loc:
        row = _one(
            conn,
            "MATCH (c:Character {id: $c})-[:LOCATED_IN]->(l:LocationNode) "
            "RETURN l.id ORDER BY l.id LIMIT 1",
            {"c": subject_cid},
        )
        loc = row[0] if row else None
    if loc and loc in nodes and _one(
        conn,
        "MATCH (l:LocationNode {id: $l}) WHERE l.type = 'Room' RETURN l.id",
        {"l": loc},
    ):
        return loc

    fallback = None
    for rm_id, blob_raw in _rows(
        conn,
        "MATCH (f:LocationNode {id: $fid})-[:CONTAINS]->(b:LocationNode)"
        "-[:CONTAINS]->(rm:LocationNode) "
        "WHERE b.type = 'Structure' AND rm.type = 'Room' "
        "RETURN rm.id, coalesce(rm.blob, '') ORDER BY rm.id",
        {"fid": place_id},
    ):
        try:
            blob = json.loads(blob_raw) if blob_raw else {}
        except Exception:
            blob = {}
        if not isinstance(blob, dict):
            continue
        rrole = blob.get("room_role") or ""
        pkey = blob.get("plan_key") or ""
        if rrole == "great_hall" or pkey == "great_hall":
            return rm_id
        if fallback is None and rrole in ("courtyard", "inner_court",
                                          "gate_passage", "outer_gate"):
            fallback = rm_id
    return fallback


def _top_held_title(held):
    if not held:
        return None
    return max(held, key=lambda r: (_ARRIVAL_TIER_ORDER.get(r[1] or "", 0), r[0]))


def _arrival_facts(conn, place_id, ruler_cid, subject_cid, kind, *, stand_in,
                   viewer_cid=None):
    """Read-only mechanical facts lines for the arrival cry prompt (empty lines
    omitted; never 'None')."""
    row = _one(
        conn,
        "MATCH (c:Character {id: $c}) RETURN c.name, coalesce(c.dynasty, ''), "
        "coalesce(c.is_noble, false), c.roles, coalesce(c.council_of, '')",
        {"c": subject_cid},
    )
    if not row:
        return []
    subj_name = str(row[0] or "").strip()
    if not subj_name:
        return []
    from db import heraldry, heraldry_store, houses, name_knowledge as nk, seekers, titles
    from db.household_generator import ROLE_CATALOG, role_key_of
    from db.placeholder_generator import is_idlike_name

    if is_idlike_name(subj_name):
        return []

    dynasty = str(row[1] or "").strip()
    is_noble = bool(row[2])
    roles = [str(r) for r in (row[3] or []) if r]
    council_of = str(row[4] or "").strip()

    masked = bool(viewer_cid and nk.is_masked(viewer_cid, subject_cid))
    held = [] if masked else list(titles._held(conn, subject_cid) or [])
    top = _top_held_title(held)
    house = ("" if masked
             else houses.house_of_row(dynasty, subj_name, is_noble, titled=bool(held)))

    lines = []
    if masked:
        lines.append("Arrival: a stranger (name not given).")
    elif subj_name.lower().startswith(("a ", "an ", "the ")):
        lines.append(f"Arrival: {subj_name} (name not given).")
    else:
        lines.append(f"Name: {subj_name}.")

    if top:
        _tid, top_tier, top_tname = top
        if top_tier and top_tname:
            lines.append(f"Title: {top_tier}, {top_tname}.")
        elif top_tname:
            lines.append(f"Title: {top_tname}.")
        elif top_tier:
            lines.append(f"Title: {top_tier}.")

    if house:
        lines.append(f"House: {house}.")

    if not stand_in and not masked:
        spec = None
        try:
            spec = (heraldry_store.arms_of_characters(conn, [subject_cid])
                    .get(subject_cid) or {}).get("arms")
            if not spec and top:
                spec = heraldry_store.title_arms(conn, [top[0]]).get(top[0])
            if spec:
                pw = heraldry.plain_words(spec)
                blz = heraldry.blazon(spec)
                if pw and blz:
                    lines.append(f"Arms: {pw} ({blz}).")
                elif blz:
                    lines.append(f"Arms: {blz}.")
        except Exception as exc:
            print(f"[herald] arrival arms unread for {subject_cid}: {exc}")

    n_ret = 0
    for v in seekers._load_visits(conn):
        if isinstance(v, dict) and v.get("leader") == subject_cid:
            n_ret = len(v.get("companions") or []) + len(v.get("guards") or [])
            break
    if n_ret > 0:
        lines.append(f"Retinue: {n_ret} in their company.")

    if kind in ("player", "noble"):
        lines.append("Purpose: comes on a visit.")
    elif kind == "envoy":
        by_cid = ""
        try:
            envoys_map = dp.load_state(conn).get("envoys") or {}
            for e in envoys_map.values():
                if (isinstance(e, dict)
                        and e.get("cid") == subject_cid
                        and e.get("state") in ("posted", "recalling")):
                    by_cid = str(e.get("by") or "").strip()
                    break
        except Exception:
            by_cid = ""
        by_cid = by_cid or council_of
        sender_name = _name_of(conn, by_cid) if by_cid else ""
        sender_top = _top_held_title(titles._held(conn, by_cid)) if by_cid else None
        if sender_name and sender_top:
            _stid, stier, stname = sender_top
            s_style = f"{stier}, {stname}" if (stier and stname) else (stname or stier or "")
            if s_style:
                lines.append(f"Purpose: comes as envoy of {sender_name} ({s_style}).")
            else:
                lines.append(f"Purpose: comes as envoy of {sender_name}.")
        elif sender_name:
            lines.append(f"Purpose: comes as envoy of {sender_name}.")
        else:
            lines.append("Purpose: comes as envoy.")
    elif kind == "guest":
        lines.append("Purpose: comes as an invited guest.")
    elif kind == "seeker":
        rkey = role_key_of([r for r in roles if r != HERALD_ROLE])
        if "Household Knight" in roles or "Knight" in roles:
            calling = "Knight"
        elif rkey and rkey in ROLE_CATALOG:
            calling = ROLE_CATALOG[rkey]["title"]
        else:
            calling = ""
        if calling:
            lines.append(f"Purpose: comes seeking service ({calling}).")
        else:
            lines.append("Purpose: comes seeking service.")

    return [ln for ln in lines if ln]


def _ask_arrival(client, snap):
    """One short completion on the background slot for an arrival cry, or None."""
    REQUESTS.append(dict(snap))
    tmpl = _ARRIVAL_STANDIN_SYSTEM if snap.get("stand_in") else _ARRIVAL_SYSTEM
    fmt_args = {
        "crier_name": snap.get("crier_name") or "the herald",
        "crier_role": snap.get("crier_role") or "herald",
        "lord_name": snap.get("lord_name") or "his lord",
        "place_name": snap.get("place_name") or "this place",
        "facts": snap.get("facts") or "",
        "kind": snap.get("kind") or "",
    }
    try:
        system = tmpl.format(**fmt_args)
    except Exception:
        system = tmpl
    try:
        user = _ARRIVAL_USER.format(**fmt_args)
    except Exception:
        user = f"{_ARRIVAL_USER}\n{fmt_args['facts']}"
    try:
        import llm_util
        from db import when as _when
        resp = client.chat.completions.create(
            model="default", max_tokens=200, temperature=0.7, timeout=40.0,
            response_format={"type": "json_object"},
            messages=[{"role": "system", "content": system},
                      {"role": "user", "content": user}],
            extra_body={"thinking_budget_tokens": 0})
        raw = (resp.choices[0].message.content or "").strip()
        block = llm_util.extract_json_block(raw)
        data = json.loads(block) if block else {}
        if not isinstance(data, dict):
            return None
        line = " ".join(str(data.get("line") or "").split())
        line = _when.strip_copied_stamp(line).strip().strip('"').strip()
        return line[:LINE_MAX] or None
    except Exception as exc:
        print(f"[herald] arrival model call failed: {exc}")
        return None


def _make_arrival_job(client, snap, nodes, pid, place_id, crier_cid, shown,
                      role_label, stand_in, subject_cid, kind, now_min):
    node_set = frozenset(nodes)

    def job(_evs=None):
        text = _ask_arrival(client, snap)
        if not text:
            return
        here = _live_locations().get(pid)
        if here is not None and here not in node_set:
            return
        from db import npc_scene
        npc_scene.show_line("herald", crier_cid, shown, text)
        _HEARD_CRIES.append({
            "fort_id": place_id,
            "crier_cid": crier_cid,
            "crier_name": shown,
            "crier_role": role_label,
            "stand_in": bool(stand_in),
            "subject_cid": subject_cid,
            "kind": kind,
            "text": text,
            "minute": int(now_min),
        })
    return job


def _queue_arrival_line(conn, crier_cid, stand_in, role_label, ruler_cid,
                        place_id, subject_cid, kind, now_min, nodes, pid,
                        unbidden=False, unannounced=False):
    """Queue the model-written arrival cry when the player is at `place_id`."""
    client = _client()
    if client is None:
        return False
    from db import name_knowledge as nk
    facts = _arrival_facts(conn, place_id, ruler_cid, subject_cid, kind,
                           stand_in=stand_in, viewer_cid=pid)
    if not facts:
        return False
    if unbidden:
        facts.append("Unbidden: nobody asked him to come; he stands at the gate.")
    if unannounced:
        facts.append("Unannounced: no letter or word came before him; he has ridden in "
                     "without warning.")
    role_word = (role_label or ("herald" if not stand_in else "steward")).strip()
    if pid and nk.knows_name(conn, pid, crier_cid):
        shown = _name_of(conn, crier_cid) or f"the {role_word}"
    else:
        shown = f"the {role_word}"
    place = _one(conn, "MATCH (l:LocationNode {id: $l}) RETURN l.name", {"l": place_id})
    place_name = (place[0] if place and place[0] else "") or "this place"
    lord_name = (_name_of(conn, ruler_cid) if ruler_cid else "") or "the lord of this hall"
    crier_name = _name_of(conn, crier_cid) or f"the {role_word}"
    snap = {
        "crier_cid": crier_cid,
        "crier_name": crier_name,
        "crier_role": role_word,
        "shown": shown,
        "stand_in": bool(stand_in),
        "lord_name": lord_name,
        "place_name": place_name,
        "fort_id": place_id,
        "subject_cid": subject_cid,
        "kind": kind,
        "facts": "\n".join(facts),
    }
    job = _make_arrival_job(client, snap, nodes, pid, place_id, crier_cid, shown,
                            role_word, stand_in, subject_cid, kind, now_min)
    return _enqueue_job(job)


def pop_heard_cries(player_id=None, locations=None):
    """Drain `_HEARD_CRIES` for `/api/idle/pulse`, dropping entries from a fort
    the player has already left."""
    if not _HEARD_CRIES:
        return []
    items = list(_HEARD_CRIES)
    _HEARD_CRIES.clear()
    loc = (locations.get(player_id)
           if (player_id and isinstance(locations, dict)) else None)
    if not loc:
        return items
    out = []
    for entry in items:
        fid = entry.get("fort_id")
        fnodes = _FORT_NODES.get(fid)
        if fnodes is None and fid:
            try:
                import tick_engine
                tconn = getattr(tick_engine, "_conn", None)
                if tconn is not None:
                    fnodes = frozenset(place_nodes(tconn, fid))
                    _FORT_NODES[fid] = fnodes
            except Exception:
                fnodes = None
        if fnodes is not None and loc not in fnodes:
            continue
        out.append(entry)
    return out


def _dungeon_cids(conn, nodes, cids, now_min):
    """Prisoners (PRISONER_OF / active gaol term) and souls in GAOL_ROLES cells."""
    ids = sorted({c for c in cids if c})
    if not ids:
        return set()
    held = set()
    try:
        from db import dungeon
        held |= set(dungeon.prisoner_cids(conn, ids))
    except Exception as exc:
        print(f"[herald] prisoner_cids unread: {exc}")
    try:
        from db import outfit_store
        if outfit_store.has_column(conn, "Character", "gaoled_until_day"):
            day_ord = (int(now_min) // 1440) if int(now_min) >= 1440 else int(dp._today(conn) or 0)
            for i in range(0, len(ids), 400):
                held |= {
                    r[0]
                    for r in _rows(
                        conn,
                        "MATCH (c:Character) WHERE c.id IN $ids "
                        "AND coalesce(c.gaoled_until_day, 0) > $d RETURN c.id",
                        {"ids": ids[i:i + 400], "d": day_ord},
                    )
                }
    except Exception as exc:
        print(f"[herald] gaoled_until_day unread: {exc}")
    try:
        from db import door_locks
        node_ids = sorted(nodes)
        gaol_rooms = set()
        cell_rooms = set()
        for i in range(0, len(node_ids), 400):
            for rm_id, blob_raw in _rows(
                conn,
                "MATCH (rm:LocationNode) WHERE rm.id IN $nids AND rm.type = 'Room' "
                "RETURN rm.id, coalesce(rm.blob, '')",
                {"nids": node_ids[i:i + 400]},
            ):
                try:
                    blob = json.loads(blob_raw) if blob_raw else {}
                except Exception:
                    blob = {}
                role = blob.get("room_role") if isinstance(blob, dict) else None
                if role in door_locks.GAOL_ROLES:
                    gaol_rooms.add(rm_id)
                    if role == "cell":
                        cell_rooms.add(rm_id)
        if gaol_rooms:
            live = _live_locations()
            gids = sorted(gaol_rooms)
            for i in range(0, len(ids), 400):
                for (cid,) in _rows(
                    conn,
                    "MATCH (c:Character)-[:LOCATED_IN]->(l:LocationNode) "
                    "WHERE c.id IN $ids AND l.id IN $gids RETURN DISTINCT c.id",
                    {"ids": ids[i:i + 400], "gids": gids},
                ):
                    held.add(cid)
            for cid in ids:
                if live.get(cid) in cell_rooms:
                    held.add(cid)
    except Exception as exc:
        print(f"[herald] gaol cell occupants unread: {exc}")
    return held


def cry_arrival(conn, fort_id, subject_cid, now_min, *, kind, unbidden=False,
                unannounced=False):
    """Castle-wide arrival cry by the seated herald or household stand-in.
    `unbidden` (visits epic): the party was refused and came anyway; a DATA
    line in the cry's facts, the words stay the model's. `unannounced`
    (follow-up A): no letter or word went before him; the same kind of line.
    Returns `{"crier_cid": str | None, "stand_in": bool, "heard": list[str]}`."""
    if kind not in ARRIVAL_KINDS:
        raise ValueError(f"unknown arrival kind: {kind!r}")
    if not fort_id or not subject_cid or not _alive(conn, subject_cid):
        return {"crier_cid": None, "stand_in": False, "heard": []}

    from db import deeds, idle_engine as ie, name_knowledge as nk
    now_min = int(now_min if now_min is not None else deeds._now(conn))
    place_id = _enclosing(conn, fort_id) or fort_id
    nodes = place_nodes(conn, place_id)
    _FORT_NODES[place_id] = frozenset(nodes)
    riders = {c for c in riding_cids(conn) if c}
    away = away_set(conn, at_fort=place_id) | riders
    away.discard(subject_cid)
    present = souls_in(conn, nodes, away=away)
    pid = dp.player_id(conn)
    ruler_cid = hr.lord_of_keep(conn, place_id)
    hid = herald_of(conn, ruler_cid) if ruler_cid else None
    held = _dungeon_cids(
        conn, nodes, set(present) | {c for c in (pid, hid) if c}, now_min,
    )
    free_present = [c for c in present if c not in held]

    crier_cid, stand_in, role_label = resolve_crier(
        conn, place_id, now_min, exclude=(subject_cid, *held),
        nodes=nodes, away=away, present=free_present,
    )
    if not crier_cid:
        return {"crier_cid": None, "stand_in": False, "heard": []}

    heard = [c for c in free_present if c != subject_cid and c not in riders]
    if crier_cid != subject_cid and crier_cid not in held and crier_cid not in heard:
        heard.append(crier_cid)
    if pid and pid in heard:
        heard.remove(pid)
        heard.insert(0, pid)
    heard = heard[:CAP_SOULS]

    # Store A: batched KNOWS_NAME (via='herald'); never writes HAS_MET
    nk.ensure_schema(conn)
    cand = list(dict.fromkeys(
        c for c in heard if c and c != subject_cid and not nk.is_masked(c, subject_cid)
    ))
    if cand:
        already = {
            r[0]
            for r in _rows(
                conn,
                "MATCH (a:Character)-[:KNOWS_NAME]->(b:Character {id: $b}) "
                "WHERE a.id IN $ks RETURN a.id",
                {"b": subject_cid, "ks": cand},
            )
        }
        todo = [c for c in cand if c not in already]
        if todo:
            rows_param = [{"a": c, "b": subject_cid} for c in todo]
            try:
                conn.execute(
                    "UNWIND $rows AS r "
                    "MATCH (a:Character {id: r.a}), (b:Character {id: r.b}) "
                    "CREATE (a)-[:KNOWS_NAME {via: 'herald', learned_minute: $m}]->(b)",
                    {"rows": rows_param, "m": int(now_min)},
                )
            except Exception:
                for c in todo:
                    nk.ensure_knows_name(conn, c, subject_cid, "herald", int(now_min))

    # Store B: in-castle arrival whereabouts (Room nodes only)
    room_id = _arrival_room_of(conn, place_id, subject_cid, nodes)
    if room_id is not None:
        for c in heard:
            if c and c != subject_cid:
                try:
                    ie._note_sighting(c, subject_cid, room_id, int(now_min))
                except Exception:
                    pass

    # Spoken model cry (only when the player is free at place_id to hear it)
    player_hears = bool(
        pid
        and pid not in away
        and pid not in held
        and (
            pid in heard
            or (subject_cid == pid
                and (pid in free_present or _herald_at(conn, pid, nodes, place_id)))
        )
    )
    if player_hears:
        try:
            _queue_arrival_line(conn, crier_cid, stand_in, role_label, ruler_cid,
                                place_id, subject_cid, kind, now_min, nodes, pid,
                                unbidden=unbidden, unannounced=unannounced)
        except Exception as exc:
            print(f"[herald] arrival line not queued: {exc}")

    return {"crier_cid": crier_cid, "stand_in": bool(stand_in), "heard": heard}


def _knows(conn, cid, deed_id):
    from db import deeds
    if deeds.has_word_cols(conn):
        row = _one(conn, "MATCH (c:Character {id: $c})-[r:KNOWS_DEED]->"
                         "(d:Deed {id: $d}) "
                         "RETURN coalesce(r.via, ''), coalesce(r.belief, '')",
                   {"c": cid, "d": deed_id})
        if not row:
            return False
        bel = deeds.belief_of(row[0], row[1])
        if cid and cid == dp.player_id(conn):
            return True     # crime-flow C2.4: belief gates nothing the player may do
        return bel not in ("heard", "disbelieved")
    return bool(_one(conn, "MATCH (c:Character {id: $c})-[:KNOWS_DEED]->"
                           "(d:Deed {id: $d}) RETURN d.id", {"c": cid, "d": deed_id}))


def proclaim(conn, herald_cid, deed_id, place_id, now_min=None, *, require_known=True):
    """Send `herald_cid` to cry `deed_id` at `place_id`. The lord is whom he serves
    (the herald map) and must KNOW the deed (any kind, his own included). Returns
    {"ok", "reason"?, "days", "immediate", "lines"}."""
    def fail(why):
        return {"ok": False, "reason": why, "error": why, "lines": []}
    from db import deeds
    now_min = int(now_min if now_min is not None else deeds._now(conn))
    lord_cid = next((l for l, h in _map(conn).items() if h == herald_cid), "")
    if not lord_cid or herald_cid not in _living_with_role(conn, [herald_cid]):
        return fail("he is no herald of yours")
    drow = _one(conn, "MATCH (d:Deed {id: $d}) RETURN d.id", {"d": deed_id})
    if not drow:
        return fail("there is no such matter")
    if require_known and not _knows(conn, lord_cid, deed_id):
        return fail("you do not know of that matter")
    ok, why = _free(conn, herald_cid)
    if not ok:
        return fail(why)
    if riding(conn, herald_cid):
        return fail("your herald is already out on a cry")
    if not _one(conn, "MATCH (l:LocationNode {id: $l}) RETURN l.id", {"l": place_id}):
        return fail("there is no such place")
    nodes = place_nodes(conn, place_id)
    imm = _herald_at(conn, herald_cid, nodes, place_id)
    day = now_min // 1440
    pname = (_one(conn, "MATCH (l:LocationNode {id: $l}) RETURN l.name",
                  {"l": place_id}) or [""])[0] or "the place"
    hname = _name_of(conn, herald_cid) or "the herald"
    text = (f"{hname} is sent to cry the matter at {pname}.")
    inst = dp.send(conn, KIND, herald_cid, "", {
        "deed_id": deed_id, "place_id": place_id, "lord_cid": lord_cid,
        "text": text}, day, from_title="Herald", to_kind="place",
        to_ident=place_id, immediate=imm)
    days = max(0, int(inst.get("arrive_day", day)) - day)
    if imm:
        lines = [f"{hname} cries the matter aloud at {pname}."]
    else:
        lines = [f"{hname} rides for {pname}; he will cry the matter there in "
                 f"{days} day{'s' if days != 1 else ''}."]
    return {"ok": True, "days": days, "immediate": bool(imm), "lines": lines,
            "inst_id": inst.get("id")}


def cry_decree(conn, lord_cid, deed_id, now_min=None):
    """THE CRY OF A DIVORCE DECREE (bf1103b-D). The lord's marriage is ended and the deed minted;
    now it is cried at his seat, so everyone present hears it and the word spreads from them like any
    proclamation. The crier is the seated herald if he is home and free, else a household stand-in
    (resolve_crier: steward, chamberlain, page, a servant); with nobody at all the cry is still made
    (those present learn the deed, nobody speaks it) - a decree is never voided for want of a crier.
    The spoken line is the model's (the herald's own prompt) and only when the lord is there to hear it;
    a stand-in's cry has no spoken line yet (no stand-in prompt exists for a decree).
    -> {"crier_cid", "stand_in", "heard", "learned"}."""
    from db import deeds
    out = {"crier_cid": None, "stand_in": False, "heard": 0, "learned": 0}
    if not lord_cid or not deed_id:
        return out
    now_min = int(now_min if now_min is not None else deeds._now(conn))
    fort = hr.fort_of(conn, lord_cid)
    if not fort:
        return out
    place_id = _enclosing(conn, fort) or fort
    try:
        crier, stand_in, _role = resolve_crier(conn, place_id, now_min)
    except Exception as exc:
        print(f"[herald] decree crier unresolved: {exc}")
        crier, stand_in = None, False
    res = declare(conn, crier or "", lord_cid, deed_id, place_id, now_min,
                  line=bool(crier and not stand_in))
    out.update({"crier_cid": crier, "stand_in": bool(stand_in),
                "heard": res.get("heard", 0), "learned": res.get("learned", 0)})
    return out


def appoint(conn, ruler_cid, cid):
    """The lord seats `cid` as his herald (one of `candidates`)."""
    if cid not in {c["cid"] for c in candidates(conn, ruler_cid)}:
        return {"ok": False, "reason": "he cannot serve as your herald", "lines": []}
    if riding(conn, herald_of(conn, ruler_cid) or ""):
        return {"ok": False, "reason": "your herald is out on a cry", "lines": []}
    seat(conn, ruler_cid, cid)
    return {"ok": True, "lines": [f"{_name_of(conn, cid)} is made your herald."]}


# ------------------------------------------------------------- the daily pass

def daily_pass(conn, day_ord, events=None):
    """Top up the courts, then let every NPC ruler's herald cry the public news
    of his house at his own seat (one cry per ruler per processed day; a time
    skip is caught up, bounded)."""
    day_ord = int(day_ord)
    try:                                 # a divorce decree whose fuse ran out in a time skip is cried now
        from db import marriage_player
        marriage_player.decree_pass(conn)
    except Exception as exc:
        print(f"[herald] decree pass skipped: {exc}")
    try:
        ensure_heralds(conn, cap=TOPUP_PER_DAY)
    except Exception as exc:
        print(f"[herald] top-up skipped: {exc}")
    from db import deeds, deed_catalog, deed_record
    st = dp.load_state(conn)
    blob = _hblob(st)
    last = int(blob.get("day") or 0)
    if last >= day_ord:
        return 0
    span = max(1, min(CATCHUP_DAYS, day_ord - last)) if last else 1
    blob["day"] = day_ord
    now = deeds._now(conn)
    r_cut = ("AND coalesce(d.rumour, false) = false "
             if deeds.has_word_cols(conn) else "")
    rows = deeds._rows(
        conn, f"MATCH (d:Deed) WHERE d.minute >= $m AND d.kind IN $k {r_cut}"
              f"RETURN {deeds._DEED_COLS}", {"m": now - 1440 * span, "k": list(PROCLAIM_KINDS)})
    cried = 0
    if rows:
        cried = _npc_cries(conn, day_ord, now, [deeds._as_deed(r) for r in rows],
                           blob, deed_catalog, deed_record, deeds, span)
    blob["done"] = blob["done"][-DONE_KEEP:]
    blob["cried"] = {k: v for k, v in blob["cried"].items() if int(v) >= day_ord - 3}
    _commit(conn, blob)
    return cried


def _commit(conn, blob):
    """Save only OUR blob onto the freshest state (a cry may have sealed or
    arrived instruments since `blob` was loaded), keeping the map and skip list
    as they now stand."""
    fresh = dp.load_state(conn)
    cur = _hblob(fresh)
    blob["of"], blob["skip"] = dict(cur["of"]), dict(cur["skip"])
    fresh["herald"] = blob
    dp.save_state(conn, fresh)


def _npc_cries(conn, day_ord, now, deed_list, blob, deed_catalog, deed_record, deeds,
               span=1):
    pid = dp.player_id(conn)
    deed_list = [d for d in deed_list
                 if not d.get("rumour")
                 and (deed_catalog.CATALOG.get(d.get("kind") or "")
                      and deed_catalog.CATALOG[d["kind"]].publicity == "public")]
    if not deed_list:
        return 0
    live = set(_living_rulers(conn))
    heralded = {r: h for r, h in blob["of"].items() if r in live and r != pid}
    if not heralded:
        return 0
    inv = deeds.involved_bulk(conn, [d["id"] for d in deed_list])
    # what each ruler KNOWS of these, in one read (never 'heard' or 'disbelieved')
    knows = {}
    wc = deeds.has_word_cols(conn)
    b_col = ", coalesce(k.via, ''), coalesce(k.belief, '')" if wc else ""
    for row in _rows(
            conn, "MATCH (c:Character)-[k:KNOWS_DEED]->(d:Deed) "
                  f"WHERE c.id IN $r AND d.id IN $d RETURN c.id, d.id{b_col}",
            {"r": sorted(heralded), "d": [d["id"] for d in deed_list]}):
        if wc and deeds.belief_of(row[2], row[3]) in ("heard", "disbelieved"):
            continue
        knows.setdefault(row[0], set()).add(row[1])
    done = set(blob["done"])
    fam_cache = {}

    def fam(c):
        if c not in fam_cache:
            fam_cache[c] = deed_record._family_of(conn, c) | {c}
        return fam_cache[c]

    # ruler -> the deeds of his house, best first
    mine = {}
    for d in deed_list:
        rows_ = inv.get(d["id"], [])
        parties = {c for c, role in rows_ if role not in deed_record._MINOR_ROLES}
        if not parties:
            continue
        if d["kind"] == "birth":
            # a birth is cried only for the ruler's own child
            near = {c for c, role in rows_ if role in ("mother", "father", "actor",
                                                       "partner")} & set(heralded)
        else:
            near = set()
            for p in parties:
                near |= (fam(p) & set(heralded))
        sal = int(getattr(deed_catalog.CATALOG[d["kind"]], "salience", 0) or 0)
        for r in near:
            if f"{r}|{d['id']}" in done:
                continue
            if r not in parties and d["id"] not in knows.get(r, ()):
                continue                 # news the ruler himself has not had
            key = (0 if r in parties else 1, -sal, -int(d.get("minute") or 0), d["id"])
            mine.setdefault(r, []).append((key, d["id"]))
    n = 0
    away = away_set(conn)
    cap = NPC_CRIES_PER_DAY * min(span, CATCHUP_ROUNDS)
    for _round in range(min(span, CATCHUP_ROUNDS)):
        pick = {r: sorted(v)[0] for r, v in mine.items() if v}
        if not pick:
            break
        for r in sorted(pick, key=lambda x: (pick[x][0], x)):
            if n >= cap:
                return n
            mine[r] = [x for x in mine[r] if x != pick[r]]    # spent, cried or not
            hid = heralded[r]
            if riding(conn, hid):
                continue
            ok, _why = _free(conn, hid, away)
            place = hr.fort_of(conn, hid) if ok else None
            if not place:
                continue
            did = pick[r][1]
            try:
                declare(conn, hid, r, did, place, now)
            except Exception as exc:
                print(f"[herald] {r}'s cry skipped: {exc}")
                continue
            blob["done"].append(f"{r}|{did}")
            blob["cried"][r] = day_ord
            n += 1
    return n
