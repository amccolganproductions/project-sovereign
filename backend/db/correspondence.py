"""
correspondence - the realm keeps in touch (VISITS & LETTERS epic, phase 6).

Rulers and their kin write to each other. SERVER SIDE ONLY: who writes, why,
and what the letter does when it lands. NO PROSE is written here (design law 4,
D4): a letter nobody in the player's view reads has no words. What a letter IS
is a GIST - {reason, writer, recipient, deed_ids, facts, sent_day} - riding
diplomacy's courier fuse as a `'correspondence'` instrument (the feast_invite
pattern, guests.register_kinds), NEVER post_engine (R8: four riders world-wide,
and every delivered NPC letter there triggers a model reply).

* WRITERS: every living ruler (any held title) and their kin - spouse, parents,
  siblings, children of 14 and over. Never the player, a prisoner, a placeholder.
* RECIPIENTS: a soul the writer KNOWS_NAME, living apart (a different fort),
  not the player, and NOT a soul in the player's keep (those letters get the
  model's voice in a later phase: `wants_voice`, skipped for now).
* THE WEEK: a writer's day is crc32(writer) % 7, so each writes at most once a
  week; the realm sends at most WEEK_BUDGET a week. The reasons come from the
  WORLD: news of a birth / death / wedding the writer knows (condolence,
  congratulation), a quarrel (a wrong done to the writer or kin), a daughter
  married away writing home, friendship upkeep between souls who think well of
  each other, and `visit_reason` (phase 1 fills it).
* ON ARRIVAL: the recipient's regard of the writer moves a little (OPINION_OF),
  the carried deeds are taught (KNOWS_DEED, via 'told', source the writer), and
  the gist goes into a bounded ring (RING_MAX) in GameState.correspondence_state,
  which a later phase materialises if the player ever reads or intercepts one.
  The instrument is then void and pruned from diplomacy_state at once.

VISIT PROPOSALS (visits epic, phase 7b, user decision D1): a ruler - or an
adult of a ruler's house - who wants to ride to ANOTHER RULER'S SEAT writes
first. The proposal is a `'correspondence'` instrument too (payload reason
'visit_proposal'), carrying a visits.py record made 'proposed' at send time
(the proposer is the guest). When it lands, the host answers ONCE, by
visits.npc_answer (the one willingness rule - not a second formula): yes ->
visits.agree and the guest rides on his day (visits.daily_step ->
noble_travel.start_visit); no -> visits.decline (a refused guest may come
anyway by visits.come_anyway's server rule); another time -> the host's
counter rides back as a 'visit_reply' instrument and the guest answers the
same way, up to visits.MAX_ROUNDS. The day is today + two letters' roads + the
guest's road + 1, so the answer is home before he must saddle. Proposals have
their own small weekly budget (VISIT_WEEK_BUDGET). The PLAYER is never a host
or a guest here: a ruler who would ride to him goes by
visits.npc_propose_to_lord (a real letter), never this lane.

NO OMNISCIENCE: nothing here toasts, tells or shows the lord anything. The
player is neither writer nor recipient, and a deed taught to a recipient is
taught to a SOUL, never to him.
"""
import datetime
import json
import zlib

KIND = "correspondence"
WEEK_BUDGET = 60            # letters the realm sends in any 7 days
DAY_CAP = 14                # and in any one day (a catch-up never floods)
RING_MAX = 200              # gists remembered
NEWS_DAYS = 40              # a deed older than this is no news
LAST_KEEP_DAYS = 90
LAST_MAX = 400
MIN_WRITER_AGE = 14
CATCHUP_DAYS = 7

NEWS_KINDS = ("birth", "stillbirth", "death_natural", "death_childbirth",
              "death_war", "wedding", "betrothal")
DEATH_KINDS = ("death_natural", "death_childbirth", "death_war")
VISIT_WEEK_BUDGET = 8       # visit proposals the realm sends in any 7 days (both lanes)
VISIT_PROPOSAL = "visit_proposal"
VISIT_REPLY = "visit_reply"
VISIT_REASONS = (VISIT_PROPOSAL, VISIT_REPLY)
VISIT_P = 0.04              # per (writer, ruler-host, week): the world's own unforced proposals (~1 a week realm-wide on the testbed: ~15 pairs may visit; the converted random decider is the main source). Road-traffic sim 11-05 (90 days, same world+seed): 0.04 -> 0.06 -> 0.10 changed nothing (28 -> 28 -> 29 proposals, 41 -> 43 -> 41 outbound trips): the relation + plan_visit verdict is the limit, not this die, and VISIT_WEEK_BUDGET (8) and visits.MAX_RIDING (12) never bind (~2 proposals a week, peak 12 journeys of every kind on the road). Left at 0.04.
FRIEND_OPINION = 50         # both ways, for a friendship visit
SEED_MIN, SEED_SPAN = 2, 3  # the opening roads: 2 + crc % 3 agreed visits
VISIT_STAY = (2, 5)
STRENGTH = {"condolence": 70, "quarrel": 60, "congratulation": 38,
            "kin_away": 24, "friendship": 14, "visit": 50}

_WARM = ("condolence", "congratulation", "kin_away", "friendship", "visit")


# ---------------------------------------------------------------- small reads

def _rows(conn, q, p=None):
    res = conn.execute(q, p or {})
    out = []
    while res.has_next():
        out.append(res.get_next())
    return out


def _one(conn, q, p=None):
    r = _rows(conn, q, p)
    return r[0] if r else None


def _crc(s):
    return zlib.crc32(s.encode("utf-8")) & 0xFFFFFFFF


def _h01(key):
    return (_crc(key) % 100_000) / 100_000.0


def _today(conn):
    row = _one(conn, "MATCH (g:GameState) RETURN g.current_date")
    return row[0].toordinal() if row and row[0] else 0


def _age(dob, today):
    if not dob:
        return 30
    try:
        d = datetime.date.fromordinal(int(today))
        return d.year - dob.year - ((d.month, d.day) < (dob.month, dob.day))
    except Exception:
        return 30


def _player(conn):
    row = _one(conn, "MATCH (c:Character) WHERE 'Player' IN c.roles "
                     "RETURN c.id ORDER BY c.id LIMIT 1")
    return row[0] if row else None


def _info(conn, ids):
    """{id: (dob, dead, placeholder, is_player, name)} in one query."""
    ids = sorted({i for i in ids if i})
    out = {}
    for lo in range(0, len(ids), 400):
        for cid, dob, dead, ph, pl, nm in _rows(
                conn, "MATCH (c:Character) WHERE c.id IN $i "
                      "RETURN c.id, c.dob, coalesce(c.is_dead, false), "
                      "coalesce(c.is_placeholder, false), 'Player' IN c.roles, "
                      "c.name", {"i": ids[lo:lo + 400]}):
            out[cid] = (dob, bool(dead), bool(ph), bool(pl), nm or "")
    return out


def _prisoners(conn, ids):
    ids = sorted({i for i in ids if i})
    got = set()
    for lo in range(0, len(ids), 400):
        try:
            got |= {r[0] for r in _rows(
                conn, "MATCH (c:Character)-[:PRISONER_OF]->(t:TitleNode) "
                      "WHERE c.id IN $i RETURN c.id", {"i": ids[lo:lo + 400]})}
        except Exception:
            pass
    return got


def _kin_sets(conn, cid):
    """(spouses, parents, children, siblings) - sets of ids, living or not."""
    from db import kin, life_deeds
    return (set(life_deeds.spouses_of(conn, cid)),
            set(kin.parents_of(conn, cid)), set(kin.children_of(conn, cid)),
            set(kin.siblings_of(conn, cid)))


def _fort(conn, cid):
    from db import life_deeds
    return life_deeds.home_fort(conn, life_deeds.location_of(conn, cid)) or ""


def _live_ok(info, cid, today, min_age=MIN_WRITER_AGE, allow_ph=False):
    rec = info.get(cid)
    if not rec:
        return False
    dob, dead, ph, pl, _nm = rec
    return not dead and (allow_ph or not ph) and not pl and _age(dob, today) >= min_age


# ------------------------------------------------------------------ the state

def configure(conn):
    """Idempotent: the GameState column (never inside a transaction), and the
    instrument kind on diplomacy's registry."""
    if not conn.__dict__.get("_sov_ddl_correspondence"):
        try:
            conn.execute("ALTER TABLE GameState ADD correspondence_state "
                         "STRING DEFAULT ''")
        except Exception:
            pass                       # already there
        conn.__dict__["_sov_ddl_correspondence"] = True
    register_kind()


def register_kind():
    try:
        from db import diplomacy
        if KIND not in getattr(diplomacy, "_KINDS", {}):
            diplomacy.register_kind(KIND, arrive=_arrive_hook,
                                    narrate=_narrate)
    except Exception as exc:
        print(f"[correspondence] register_kind skipped: {exc}")


def load_state(conn):
    try:
        row = _one(conn, "MATCH (g:GameState) RETURN g.correspondence_state")
    except Exception:
        configure(conn)
        row = _one(conn, "MATCH (g:GameState) RETURN g.correspondence_state")
    st = {}
    if row and row[0]:
        try:
            st = json.loads(row[0])
        except Exception:
            st = {}
    if not isinstance(st, dict):
        st = {}
    if not isinstance(st.get("ring"), list):
        st["ring"] = []
    if not isinstance(st.get("sent"), dict):
        st["sent"] = {}
    if not isinstance(st.get("last"), dict):
        st["last"] = {}
    if not isinstance(st.get("vsent"), dict):
        st["vsent"] = {}
    try:
        st["cursor"] = int(st.get("cursor") or 0)
    except Exception:
        st["cursor"] = 0
    return st


def save_state(conn, st):
    """One short write, outside any transaction (the big-string rollback law)."""
    conn.execute("MATCH (g:GameState) SET g.correspondence_state = $s",
                 {"s": json.dumps(st, separators=(",", ":"))})


def gist_of(conn, gist_id):
    """The remembered gist (a dict) of an arrived letter, else None."""
    for g in load_state(conn)["ring"]:
        if g.get("id") == gist_id:
            return dict(g)
    return None


def _narrate(conn, inst):
    """Fixed third-person narration of the terms - never a soul's own line."""
    p = inst.get("payload") or {}
    return (f"A letter of {p.get('reason', 'news')} rides from "
            f"{inst.get('from_cid', '')} to {inst.get('to_cid', '')}.")


# ----------------------------------------------------------------- the player

def wants_voice(conn, recipient, _pplace=None):
    """HOOK (a later phase): True for a recipient in the PLAYER'S keep. Such a
    letter is to be written by the model, so the server-side gist skips it
    today."""
    try:
        from db import life_deeds, word
        pid = _player(conn)
        if not pid or not recipient:
            return False
        pplace = _pplace
        if pplace is None:
            pplace = word.lord_place(conn, pid, locations={})
        if not pplace:
            return False
        loc = life_deeds.location_of(conn, recipient)
        if not loc:
            return False
        if word.place_of(conn, loc) == pplace:
            return True
        return life_deeds.home_fort(conn, loc) == pplace
    except Exception as exc:
        print(f"[correspondence] wants_voice skipped: {exc}")
        return False


# ------------------------------------------------------------ the visit lane

def _visit_budget_left(st, day_ord):
    used = sum(int(n) for d, n in st["vsent"].items()
               if int(day_ord) - 6 <= int(d) <= int(day_ord))
    return max(0, VISIT_WEEK_BUDGET - used)


def _rulers_cached(conn, day_ord):
    """The living landed souls, once a week per connection."""
    week = int(day_ord) // 7
    c = conn.__dict__.get("_sov_corr_rulers")
    if c and c[0] == week:
        return c[1]
    from db import lieges
    r = set(lieges.top_tiers_of(conn, None))
    conn.__dict__["_sov_corr_rulers"] = (week, r)
    return r


# A lord and his vassal, or kin, see each other oftener than strangers: the 60-day cooldown
# between a pair (visits.PROPOSE_RECENT_DAYS) is 30 for homage / counsel / kin. Road-traffic
# sim 11-05 (90 days, same world+seed): 9 of 25 refused ruler picks were "a visit between the
# pair within 60 days", nearly all of them lieges.
CLOSE_RECENT_DAYS = 30
CLOSE_PURPOSES = ("homage", "counsel", "kin")

# Why the LAST plan_visit refused ("recent", "overlap", "at_war", ...): road_traffic.py counts
# these. Diagnostic only; nothing in the game reads it.
LAST_REFUSAL = {"why": ""}


def _refuse(why):
    LAST_REFUSAL["why"] = why
    return None


def plan_visit(conn, guest, host, purpose, day_ord, near=0, seeded=False):
    """What a visit of `guest` to `host`'s seat would be, or None when it may
    not be written: {arrive, stay, courier, road, host_fort}.

    The PLAYER is never a party and never a host's roof-mate (D1: he is written
    to by visits.npc_propose_to_lord, a real letter, and a ruler never rides to
    him unannounced). `arrive` = today + two letters' roads + the guest's road
    + 1 (+ `near`), so the answer is home before he must saddle; the whole of
    visits.verdict (dead, held, in the field, at war, overlap, reachability)
    must pass on that day."""
    from db import diplomacy, visits
    if not guest or not host or guest == host:
        return _refuse("self")
    pid = _player(conn)
    if pid in (guest, host):
        return _refuse("player")
    if wants_voice(conn, host) or wants_voice(conn, guest):
        return _refuse("voice")                           # a soul of the player's keep
    g = visits._guests()
    hf = visits.host_fort_of(conn, host)
    if not hf:
        return _refuse("no_fort")
    if pid and hf == visits.host_fort_of(conn, pid):
        return _refuse("player_roof")                           # under the player's roof
    home = g._fort_of_char(conn, guest)
    home = (g._normalize_fort(conn, home) if home else "") or ""
    if not home or home == hf:
        return _refuse("same_fort")
    if g._in_field(conn, host):
        return _refuse("host_in_field")
    c = diplomacy.courier_days(conn, diplomacy.where_is(conn, guest),
                               diplomacy.where_is(conn, host))
    rd = visits._road(conn, guest, hf)
    arrive = int(day_ord) + (0 if seeded else 2 * int(c)) + int(rd) + 1 + int(near)
    stay = VISIT_STAY[0] + _crc(f"vstay|{guest}|{host}|{int(day_ord)}") % (
        VISIT_STAY[1] - VISIT_STAY[0] + 1)
    if visits._recent_between(conn, guest, host, int(day_ord),
                              CLOSE_RECENT_DAYS if purpose in CLOSE_PURPOSES else None):
        return _refuse("recent")
    ok, _why = visits.verdict(conn, guest, host, arrive, purpose, stay)
    if not ok:
        return _refuse(_why or "verdict")
    return {"arrive": arrive, "stay": stay, "courier": int(c), "road": int(rd),
            "host_fort": hf}


def _relation(conn, writer, recipient):
    """(purpose, why) for a writer who may ride to this ruler's seat, from the
    WORLD: a liege (homage), a vassal (counsel), kin, a friend. None else."""
    from db import lieges, visits
    if lieges.liege_of(conn, writer) == recipient:
        return "homage", "visit_liege"
    if lieges.liege_of(conn, recipient) == writer:
        return "counsel", "visit_vassal"
    try:
        sp, pa, ch, sib = _kin_sets(conn, writer)
        if recipient in (sp | pa | ch | sib):
            return "kin", "visit_kin"
    except Exception:
        pass
    a = visits._opinion(conn, writer, recipient)
    b = visits._opinion(conn, recipient, writer)
    if a >= FRIEND_OPINION and b >= FRIEND_OPINION:
        return "friendship", "friendship"
    return None


def visit_reason(conn, writer, recipient, day_ord):
    """A reason for `writer` to propose a visit to ruler `recipient`'s seat -
    {purpose, why, facts, deed_ids} - or None. The weekly keyed die comes first
    (cheap); then the relation (liege / vassal / kin / friend), then plan_visit
    (the full visits.verdict), so a reason returned is a visit that can be."""
    day_ord = int(day_ord)
    if _h01(f"corr|visit|{day_ord // 7}|{writer}|{recipient}") >= VISIT_P:
        return None
    if recipient not in _rulers_cached(conn, day_ord):
        return None                           # a ruler's SEAT, not a household
    rel = _relation(conn, writer, recipient)
    if not rel:
        return None
    purpose, why = rel
    if not plan_visit(conn, writer, recipient, purpose, day_ord):
        return None
    return {"purpose": purpose, "why": why, "facts": [purpose, why],
            "deed_ids": []}


def propose_visit(conn, guest, host, purpose, day_ord, why="", st=None):
    """Write the proposal: a visits.py record 'proposed' (the guest proposes)
    and its instrument on diplomacy's fuse. NEVER a post ItemNode (R8). Spends
    the visit lane's weekly budget; None (nothing created) when the budget is
    spent or the visit cannot be. `st` is the caller's correspondence state
    (decide() saves it); alone, this loads and saves its own.
    Returns the payload, with the instrument's `id` and `arrive_day`."""
    from db import diplomacy, visits
    day_ord = int(day_ord)
    own = st is None
    if own:
        st = load_state(conn)
    if _visit_budget_left(st, day_ord) <= 0:
        return None
    plan = plan_visit(conn, guest, host, purpose, day_ord)
    if not plan:
        return None
    vid = visits.create(conn, guest, host, purpose, plan["arrive"], plan["stay"],
                        "guest")
    payload = {"reason": VISIT_PROPOSAL, "writer": guest, "recipient": host,
               "visit_id": vid, "purpose": purpose, "deed_ids": [],
               "facts": [_short(purpose), _short(why)][:2],
               "sent_day": day_ord}
    try:
        inst = diplomacy.send(conn, KIND, guest, host, payload, day_ord)
    except Exception as exc:
        print(f"[correspondence] visit proposal not sent: {exc}")
        visits.cancel(conn, vid, "no_letter")
        return None
    payload["id"] = inst.get("id")
    payload["arrive_day"] = inst.get("arrive_day")
    st["vsent"][str(day_ord)] = int(st["vsent"].get(str(day_ord)) or 0) + 1
    st["vsent"] = {d: n for d, n in st["vsent"].items() if int(d) >= day_ord - 14}
    if own:
        save_state(conn, st)
    return payload


def _visit_arrival(conn, inst, p, day):
    """A visit proposal / reply landed on the soul who owes the answer. He
    answers ONCE, by visits.npc_answer. Returns (descriptors, outcome): an
    'another time' is countered (the day pushed past the answer's road home)
    and the counter rides back as a 'visit_reply' spawn."""
    from db import diplomacy, visits
    vid = p.get("visit_id") or ""
    v = visits.get(conn, vid) if vid else None
    if not v or v["state"] != "proposed":
        return [], "moot"                      # called off, or settled elsewhere
    if visits.answerer_cid(v) != inst.get("to_cid"):
        return [], "moot"
    r = visits.npc_answer(conn, vid)
    if r is None:
        return [], "moot"
    if r.get("held"):
        return [{"hold": True}], "held"       # the ruler's model is being asked off the tick
    who, ans = r["answerer"], r["answer"]
    other = visits.proposer_cid(v)
    visits.record_last(conn, vid, who, ans, r.get("arrive_day") or 0,
                       r.get("why") or "")
    visits.note_answer(conn, vid, who, ans, int(v.get("round") or 0))
    if ans == "yes":
        visits.agree(conn, vid)
        return [], "yes"
    if ans == "no":
        visits.decline(conn, vid)             # a guest may then come anyway (server rule)
        return [], "no"
    back = diplomacy.courier_days(conn, diplomacy.where_is(conn, who),
                                  diplomacy.where_is(conn, other))
    nd = max(int(r["arrive_day"]), int(day) + int(back) + int(v.get("road") or 0) + 1)
    visits.counter(conn, vid, nd, who)
    spawn = {"kind": KIND, "from_cid": who, "to_cid": other,
             "reply_of": inst.get("id"),
             "payload": {"reason": VISIT_REPLY, "writer": who, "recipient": other,
                         "visit_id": vid, "purpose": v.get("purpose") or "",
                         "deed_ids": [], "facts": [_short(v.get("purpose") or "")],
                         "sent_day": int(day)}}
    return [{"spawn": spawn}], "another_time"


def seed_visits(conn, day_ord, st=None):
    """The opening roads (R7): a few already-AGREED visits between rulers with
    near days, so the roads, the heralds and word_spread's travellers are not
    empty in the first fortnight. Deterministic (crc), the same verdict as any
    visit, no instrument: they were arranged before the story began. Returns
    the visit ids made."""
    from db import lieges, visits
    day_ord = int(day_ord)
    rset = _rulers_cached(conn, day_ord) - {_player(conn)}
    rulers = sorted(rset,
                    key=lambda c: (_crc(f"seed|{c}"), c))
    want = SEED_MIN + _crc(f"seedn|{len(rulers)}") % SEED_SPAN
    made, tried = [], 0
    for w in rulers:
        if len(made) >= want or tried >= 60:
            break
        pool = []
        lg = lieges.liege_of(conn, w)
        if lg:
            pool.append(lg)
        try:
            sp, pa, ch, sib = _kin_sets(conn, w)
            pool += sorted(sp | pa | ch | sib, key=lambda c: (_crc(f"seedk|{w}|{c}"), c))
        except Exception:
            pass
        pool += sorted((c for c in visits._vassals_of(conn, w)),
                       key=lambda c: (_crc(f"seedv|{w}|{c}"), c))[:2]
        seen = set()
        for r in pool:
            if r in seen or r not in rset:
                continue
            seen.add(r)
            tried += 1
            rel = _relation(conn, w, r)
            if not rel:
                continue
            purpose, _why = rel
            plan = plan_visit(conn, w, r, purpose, day_ord, near=len(made),
                              seeded=True)
            if not plan:
                continue
            vid = visits.create(conn, w, r, purpose, plan["arrive"], plan["stay"],
                                "guest")
            if visits.agree(conn, vid):
                made.append(vid)
            break
    return made


# -------------------------------------------------------------------- writers

def writers(conn, day_ord=None):
    """Sorted ids of every soul who may write: living rulers and their kin
    (spouse, parents, siblings, children of 14 and over). The player, a
    prisoner and a placeholder never."""
    from db import lieges
    today = int(day_ord if day_ord is not None else _today(conn))
    rulers = sorted(lieges.top_tiers_of(conn, None))
    pool, seen = set(rulers), set()
    for r in rulers:
        seen.add(r)
        try:
            sp, pa, ch, sib = _kin_sets(conn, r)
        except Exception:
            continue
        pool |= sp | pa | sib | ch
    info = _info(conn, pool)
    out = {c for c in pool if _live_ok(info, c, today)}
    out -= _prisoners(conn, out)
    return sorted(out)


def _writers_cached(conn, day_ord):
    week = int(day_ord) // 7
    c = conn.__dict__.get("_sov_corr_writers")
    if c and c[0] == week:
        return c[1]
    w = writers(conn, day_ord)
    conn.__dict__["_sov_corr_writers"] = (week, w)
    return w


# --------------------------------------------------------------- the deciders

def _circle(conn, w):
    """Everything the decider reads about one writer, once."""
    sp, pa, ch, sib = _kin_sets(conn, w)
    ops = {}
    for rid, sc in _rows(conn, "MATCH (a:Character {id: $a})-[o:OPINION_OF]->"
                               "(b:Character) RETURN b.id, o.score",
                         {"a": w}):
        if sc is not None:
            ops[rid] = int(sc)
    return {"sp": sp, "pa": pa, "ch": ch, "sib": sib,
            "kin": sp | pa | ch | sib, "ops": ops, "fort": _fort(conn, w)}


def _recent_deeds(conn, w, kinds, lo, sink_victims=None):
    """The writer's own KNOWS_DEED rows of `kinds` since minute `lo`, a deed he
    could not put a name to left out."""
    return _rows(
        conn, "MATCH (c:Character {id: $c})-[r:KNOWS_DEED]->(d:Deed) "
              "WHERE d.kind IN $k AND d.minute >= $lo "
              "AND coalesce(d.part_of, '') = '' "
              "AND coalesce(d.rumour, false) = false "
              "AND NOT r.via IN ['saw_unknown', 'told_unknown', 'pieced_unknown'] "
              "RETURN d.id, d.kind, d.minute, d.severity, d.victim_id "
              "ORDER BY d.minute DESC, d.id LIMIT 60",
        {"c": w, "k": list(kinds), "lo": int(lo)})


def _quarrel_kinds():
    try:
        from db import deed_catalog
        return [k for k, s in deed_catalog.CATALOG.items()
                if s.family in ("violence", "theft")]
    except Exception:
        return ["murder", "assault", "theft", "poison"]


def _candidates(conn, w, ctx, day_ord, pctx):
    """[(strength, dice, reason, recipient, deed_ids, facts)] for one writer."""
    from db import deeds, kin, name_knowledge as nk, life_deeds
    today = day_ord
    out = []
    lo = (day_ord - NEWS_DAYS) * 1440
    last = pctx["last"]
    week = day_ord // 7
    rulers = pctx["rulers"]
    pid = pctx["pid"]

    def eligible(r, info, named=True, ph_ok=False):
        if not r or r == w or r == pid or r in pctx["bad"]:
            return False
        if not _live_ok(info, r, today, allow_ph=ph_ok):
            return False
        if named and not nk.knows_name(conn, w, r):
            return False
        if _fort(conn, r) == ctx["fort"] and ctx["fort"]:
            return False                       # under one roof: no letter
        if wants_voice(conn, r, pctx["pplace"]):
            return False
        return True

    def cool(key):
        return f"{_crc(key):08x}" in last

    def add(strength, reason, r, dids, facts, key):
        if cool(key):
            return
        out.append((strength, _h01(f"corr|{week}|{w}|{r}|{reason}"), reason,
                    r, list(dids), list(facts), key))

    # (a) news and (c) quarrel come from deeds the writer knows
    rows = _recent_deeds(conn, w, NEWS_KINDS, lo)
    qkinds = _quarrel_kinds()
    qrows = _recent_deeds(conn, w, qkinds, lo)
    dids = [r[0] for r in rows] + [r[0] for r in qrows]
    cast = deeds.cast_bulk(conn, dids) if dids else {}
    pool = set()
    for did in dids:
        for cid, _role in cast.get(did, ()):
            pool.add(cid)
    for did, kd, _m, _sev, _v in rows:
        for cid, _role in cast.get(did, ()):
            try:
                pool |= set(kin.close_kin(conn, cid, include_self=False))
            except Exception:
                pass
    info = _info(conn, pool | set(ctx["kin"]) | set(ctx["ops"]))
    for did, kd, _m, _sev, _v in rows:
        members = [c for c, _r in cast.get(did, ())]
        names = [info[c][4] for c in members if c in info and info[c][4]][:2]
        facts = [f"{kd} of {names[0]}" if names else kd]
        want = set()
        if kd in DEATH_KINDS:
            for c in members:
                try:
                    want |= set(kin.close_kin(conn, c, include_self=False))
                    want |= set(life_deeds.spouses_of(conn, c))
                except Exception:
                    pass
            want -= set(members)
            reason = "condolence"
        elif kd in ("stillbirth",):
            want = set(members)
            for c in members:
                want |= set(kin.parents_of(conn, c))
            reason = "condolence"
        else:
            want = set(members)
            for c in members:
                try:
                    want |= set(kin.parents_of(conn, c))
                    want |= set(kin.siblings_of(conn, c))
                except Exception:
                    pass
            reason = "congratulation"
        for r in sorted(want):
            if not eligible(r, info):
                continue
            near = r in ctx["kin"] or ctx["ops"].get(r, 0) >= 10 or r in rulers
            if not near:
                continue
            s = STRENGTH[reason] + (10 if r in ctx["kin"] else 0)
            add(s, reason, r, [did], facts, f"{reason}|{w}|{r}|{did}")
    mine = {w} | ctx["kin"]
    for did, kd, _m, sev, victim in qrows:
        if victim not in mine or int(sev or 0) < 3:
            continue
        for c, role in cast.get(did, ()):
            if role != "actor" or not eligible(c, info):
                continue
            nm = info[c][4]
            add(STRENGTH["quarrel"] + min(10, int(sev or 0)), "quarrel", c,
                [did], [f"{kd} by {nm}" if nm else kd],
                f"quarrel|{w}|{c}|{did}")

    # (b) a daughter / son married away writes home
    if ctx["sp"]:
        for r in sorted(ctx["pa"] | ctx["sib"]):
            if r not in info:
                info.update(_info(conn, [r]))
            if not eligible(r, info):
                continue
            if _h01(f"corr|away|{week}|{w}|{r}") > 0.30:
                continue
            add(STRENGTH["kin_away"], "kin_away", r, [], [],
                f"kin_away|{w}|{r}")

    # (d) friendship upkeep: they think well of each other and live apart
    friends = sorted((sc, rid) for rid, sc in ctx["ops"].items() if sc >= 40)
    checked = 0
    for sc, r in friends[::-1]:
        if checked >= 4:
            break
        if r not in info:
            info.update(_info(conn, [r]))
        if not eligible(r, info):
            continue
        checked += 1
        back = _one(conn, "MATCH (a:Character {id: $a})-[o:OPINION_OF]->"
                          "(b:Character {id: $b}) RETURN o.score",
                    {"a": r, "b": w})
        if not back or back[0] is None or int(back[0]) < 30:
            continue
        if _h01(f"corr|friend|{week}|{w}|{r}") > 0.12:
            continue
        add(STRENGTH["friendship"] + (sc - 40) // 10, "friendship", r, [], [],
            f"friendship|{w}|{r}|{week // 4}")

    # (e) a visit to a ruler's seat: kin, liege, vassals, friends - only RULERS
    # (the seat is the host), and the keyed die inside visit_reason keeps the
    # world's own proposals rare.
    from db import lieges, visits
    vpool = set(ctx["kin"]) | {rid for rid, sc in ctx["ops"].items()
                               if sc >= FRIEND_OPINION}
    lg = lieges.liege_of(conn, w)
    if lg:
        vpool.add(lg)
    vpool |= set(visits._vassals_of(conn, w))
    vpool &= rulers
    for r in sorted(vpool):
        try:
            v = visit_reason(conn, w, r, day_ord)
        except Exception:
            v = None
        if not v:
            continue
        if r not in info:
            info.update(_info(conn, [r]))
        # (a liege, a vassal, kin or a friend is a name the writer knows by the
        # very bond that gives the reason: no name-knowledge gate here; and a
        # host not yet enriched is still a lord at his seat: the unwritten
        # ruler receives, the instrument carries no prose)
        if eligible(r, info, named=False, ph_ok=True):
            add(STRENGTH["visit"], "visit", r, v.get("deed_ids", []),
                v.get("facts", []), f"visit|{w}|{r}|{week // 8}")
    return out


def _budget_left(st, day_ord):
    used = sum(int(n) for d, n in st["sent"].items()
               if day_ord - 6 <= int(d) <= day_ord)
    return max(0, WEEK_BUDGET - used)


def _short(s, n=60):
    return str(s)[:n]


def _keep_writer(conn, writer, recipient, reason, day_ord):
    """The soul who decided to write keeps that in his DECISION LEDGER (user 11-05) - to whom
    and for what sort of reason (DATA) - when it touches the lord or a soul he knows; a letter
    between two strangers far away is the realm's own business. Never raises."""
    try:
        from db import decisions, ruler_mind
        if not ruler_mind.touches(conn, writer, [recipient]):
            return False
        return decisions.record(
            conn, writer, "wrote_letter",
            {"to": ruler_mind._name(conn, recipient),
             "about": str(reason or "").replace("_", " ")}, day=int(day_ord))
    except Exception as exc:
        print(f"[correspondence] writer's decision not kept: {exc}")
        return False


def decide(conn, day_ord, send=True):
    """One day's decision: the writers whose weekday it is each offer their
    strongest reason; by strength then keyed dice the realm sends at most the
    week's budget. Returns the list of payloads sent (instrument ids on them)."""
    from db import diplomacy, lieges, word
    day_ord = int(day_ord)
    st = load_state(conn)
    left = min(DAY_CAP, _budget_left(st, day_ord))
    if left <= 0:
        return []
    today_writers = [w for w in _writers_cached(conn, day_ord)
                     if _crc(f"corrday|{w}") % 7 == day_ord % 7]
    if not today_writers:
        return []
    pid = _player(conn)
    pplace = None
    try:
        pplace = word.lord_place(conn, pid, locations={}) if pid else None
    except Exception:
        pass
    pctx = {"last": st["last"], "pid": pid, "pplace": pplace, "bad": set(),
            "rulers": set(lieges.top_tiers_of(conn, None))}
    best = []
    for w in today_writers:
        try:
            ctx = _circle(conn, w)
            cands = _candidates(conn, w, ctx, day_ord, pctx)
        except Exception as exc:
            print(f"[correspondence] {w} skipped: {exc}")
            continue
        if cands:
            cands.sort(key=lambda c: (-c[0], c[1], c[3]))
            best.append((w, cands[0]))
    best.sort(key=lambda b: (-b[1][0], b[1][1], b[0]))
    sent = []
    inflight = {(i.get("from_cid"), i.get("to_cid")) for i in
                diplomacy.load_state(conn)["instruments"].values()
                if i.get("kind") == KIND and i.get("state") == "riding"}
    for w, (strength, _d, reason, r, dids, facts, key) in best:
        if len(sent) >= left:
            break
        if (w, r) in inflight:
            continue
        payload = {"reason": reason, "writer": w, "recipient": r,
                   "deed_ids": dids[:3], "facts": [_short(f) for f in facts[:3]],
                   "sent_day": day_ord}
        if reason == "visit" and send:
            # a visit proposal is its own lane: a visits.py record plus the
            # instrument, under its own weekly budget (facts = [purpose, why])
            got = propose_visit(conn, w, r, (facts + [""])[0], day_ord,
                                why=(facts + ["", ""])[1], st=st)
            if not got:
                continue
            payload = got
        elif send:
            inst = diplomacy.send(conn, KIND, w, r, payload, day_ord)
            payload["id"] = inst.get("id")
            payload["arrive_day"] = inst.get("arrive_day")
        st["last"][f"{_crc(key):08x}"] = day_ord
        sent.append(payload)
        if send:
            _keep_writer(conn, w, r, reason, day_ord)
    if send and sent:
        st["sent"][str(day_ord)] = len(sent)
    # keep the state small
    st["sent"] = {d: n for d, n in st["sent"].items() if int(d) >= day_ord - 14}
    st["last"] = {k: d for k, d in st["last"].items()
                  if int(d) >= day_ord - LAST_KEEP_DAYS}
    if len(st["last"]) > LAST_MAX:
        keep = sorted(st["last"].items(), key=lambda kv: (-kv[1], kv[0]))
        st["last"] = dict(keep[:LAST_MAX])
    if send:
        save_state(conn, st)
    return sent


def daily_pass(conn, day_ord, events=None, from_day=None):
    """The day pass: every day since the cursor (at most CATCHUP_DAYS, so a
    jump of the clock or a Span's days are not lost) is decided once. Never
    raises. Returns the number of letters sent."""
    day_ord = int(day_ord)
    n = 0
    try:
        configure(conn)
        st = load_state(conn)
        if not st.get("seeded"):
            # once, ever: the opening roads (stamped first, so a failure
            # below can never seed twice)
            st["seeded"] = day_ord
            save_state(conn, st)
            try:
                seed_visits(conn, day_ord)
            except Exception as exc:
                print(f"[correspondence] opening visits skipped: {exc}")
            st = load_state(conn)
        cur = st["cursor"]
        if cur >= day_ord:
            return 0
        if not cur:
            cur = int(from_day) if from_day is not None else day_ord - 1
        first = max(cur + 1, day_ord - CATCHUP_DAYS + 1)
        for d in range(first, day_ord + 1):
            n += len(decide(conn, d))
        st = load_state(conn)
        st["cursor"] = day_ord
        save_state(conn, st)
    except Exception as exc:
        print(f"[correspondence] day {day_ord} skipped: {exc}")
    return n


# -------------------------------------------------------------------- arrival

def _delta(reason, key):
    h = _crc(key)
    if reason in _WARM:
        return 1 + h % 3                  # +1 .. +3
    if reason == "quarrel":
        return -(2 + h % 3)               # -2 .. -4
    return 0


def _arrive_hook(conn, inst, day):
    """The letter lands (diplomacy._arrive). Server-side effects only, then the
    instrument is void: diplomacy._prune drops it from diplomacy_state."""
    p = inst.get("payload") or {}
    w, r = p.get("writer") or inst.get("from_cid"), p.get("recipient") or inst.get("to_cid")
    reason = p.get("reason") or "news"
    inst["state"] = "void"
    inst["void_why"] = "delivered"
    inst["answered_day"] = int(day)
    descs, outcome = [], ""
    if reason in VISIT_REASONS:
        try:
            descs, outcome = _visit_arrival(conn, inst, p, day)
        except Exception as exc:
            print(f"[correspondence] visit answer skipped: {exc}")
        if outcome == "held":
            # the answerer's model is being asked off the tick (ruler_mind): the letter stays on
            # the road (diplomacy._arrive reads the hold) and lands again next pass
            inst.pop("void_why", None)
            inst.pop("answered_day", None)
            return descs
    try:
        info = _info(conn, [w, r])
        alive_r = r in info and not info[r][1]
        if alive_r and r != _player(conn) and reason not in VISIT_REASONS:
            d = _delta(reason, f"corr|{inst.get('id')}|{w}|{r}")
            if d and w in info and not info[w][1]:
                from db import drama_engine
                drama_engine._bump_edge(conn, r, w, "OPINION_OF", d)
            _teach(conn, r, w, p.get("deed_ids") or [], day)
    except Exception as exc:
        print(f"[correspondence] arrival effects skipped: {exc}")
    try:
        st = load_state(conn)
        st["ring"].append({"id": inst.get("id"), "reason": reason, "writer": w,
                           "recipient": r, "deed_ids": (p.get("deed_ids") or [])[:3],
                           "facts": (p.get("facts") or [])[:3],
                           "sent_day": int(p.get("sent_day") or inst.get("sent_day") or 0),
                           "arrived_day": int(day)})
        if reason in VISIT_REASONS:
            st["ring"][-1]["visit_id"] = p.get("visit_id") or ""
            st["ring"][-1]["outcome"] = outcome
        if len(st["ring"]) > RING_MAX:
            st["ring"] = st["ring"][-RING_MAX:]
        save_state(conn, st)
    except Exception as exc:
        print(f"[correspondence] ring write skipped: {exc}")
    return descs


def _teach(conn, recipient, writer, deed_ids, day):
    """The deeds a letter carries become known to the recipient, the way a
    carrier's tale does (word_spread._carry: deeds.learn via 'told')."""
    from db import deeds, drama_engine, word_spread
    minute = int(day) * 1440 + 720
    try:
        minute = max(minute, int(drama_engine.now_abs(conn)))
    except Exception:
        pass
    for did in deed_ids:
        deed = deeds.get(conn, did)
        if not deed:
            continue
        try:
            feel = word_spread._feel_for(deed)
        except Exception:
            feel = False
        deeds.learn(conn, recipient, did, "told", minute, feel=feel,
                    queue=False, source=writer, hops=1)


register_kind()
