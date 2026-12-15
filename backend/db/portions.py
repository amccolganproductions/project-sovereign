"""portions.py - kin live on a PORTION from the head of their house (scarcity v2.14/v2.15 F, G; phase 4).

THE RULE (user, 2026-10-25): balance comes from who pays whom, never a cap. Before this module the
wife, the younger sons, the widowed mother, the unlanded uncle had no income at all: they lived on
board and nothing else, while the household bill left the chest and left the map (phase 3 fixed the
servants). Now the HEAD OF HOUSE pays each dependent kinsman an allowance out of his chest, into the
kinsman's own purse, wherever on the map he lives (the roof he sleeps under feeds him; his OWN house
pays his portion).

WHO IS THE HEAD. A living titleholder of the soul's line, found by walking UP k generations (through
the dead: a dead father still ties a nephew to his uncle's house) and DOWN j generations from there,
k <= 3, j <= 3, k + j <= 4. That covers parents, grandparents, children, grandchildren, siblings, uncles
and aunts, nephews and nieces, first cousins (through a dead parent too) and their children. The
nearest head wins (a father beats a distant cousin who is a king); at equal distance a spouse beats
blood beats a widow's claim, then the higher tier, then the lower id. A soul whose line has NO landed
head draws nothing: "a house without land" (scarcity v2.16 builds exiled houses in a later thread; the
reason string is the seam). `house_head_of` is the one door; `feasts.ruling_house_of` falls back to it
for the collaterals it never found, and `death_engine._estate_plan` shares that walk.

WHO DRAWS. Every living, unlanded kinsman of a head, except: a titleholder (he lives on his land); a
monk, nun or priest (the church keeps him); an outlaw (cut off by law); a child under CHILD_AGE; a
daughter, sister or niece married into another man's house (the husband's house keeps her; a wife
whose husband draws in the same house is covered by his portion); a secret lover's child (a line on
the steward's book would publish the secret); a minor who has an estate of his own to live on.
A captive is paid as usual. A bastard or concubine-born child draws half (a bastard is treated as
acknowledged: the code has no acknowledgement flag). A remarried widow keeps her dower, a third of the
spouse's share, from the house she was widowed out of.

WHAT EACH EXPECTS (EXPECTED_D x the head's RANK_MULT): by relation and birth order, in pence a month.
What the head PAYS is his own affair: his temperament (compassion less greed) and his means (the
household-by-means scale) move what he pays, never what they expect. A miser pays below the
expectation and the kin's opinion of him falls a little every month; a generous lord pays above it
and it rises. The player sets each portion himself (cut / pin / customary / generous / a figure); a
setting binds from the NEXT account (`portions_next`), so toggling is no lever. A gift in person
counts toward the month.

A WAGE COUNTS. A kinsman who draws a wage (wages_pay's book) from anyone has it counted against what
he expects: the house pays only the difference.

The module reads in bulk (a handful of set queries and the kin index), does its sums in memory and
hands back the month's credits for ONE batched write; opinion moves ride one batched write as well.
Everything is a function of the graph, the finance state and the month, so a jump and a day-by-day run
agree. No random, no model call.
"""
import datetime
import json
import time

from db import finance_model as fm
from db import pass_memo

TIER_ORDER = {"Count": 1, "Duke": 2, "King": 3, "Emperor": 4}

# Reach of the head's line: generations up the soul's ancestry, generations down from there, and the
# total (scarcity v2.15 F: "3 hops" - an uncle is 2 up/1 down, a nephew 1 up/2 down, a cousin 2/2).
MAX_UP, MAX_DOWN, MAX_DIST = 3, 3, 4

# What a customary portion is, in pence a month, for a COUNT's kin (scarcity v2.15 F). Spirit of
# feasts.TIER_INCOME (a count's month ~650d) and finance_model.WAGE_BY_RANK (an officer 40d, a knight
# 30d): a wife has her pin money and her wardrobe, a younger son a knight's keep, a cousin the least.
EXPECTED_D = {
    "spouse": 40,         # wife or husband of the head
    "heir": 30,           # the eldest living trueborn child
    "younger_son": 24,    # any other son (a knight's wage is 30)
    "daughter": 18,       # an unwed daughter's pin money (her dowry is a separate sum)
    "sibling": 24,        # a brother or sister of the head
    "parent": 40,         # a widowed mother's dower is the customary third of the lordship; also an aged father
    "uncle": 16,          # an unlanded uncle or aunt
    "cousin": 10,         # nephews, nieces, cousins, grandchildren: the distant dependants
}
# The head's rank scales every row (scarcity v2.15 F: Count, Duke, King); the ratio of the realms'
# monthly intakes in feasts.TIER_INCOME (650 : 1800 : 4000) tempered, because a duke's kin are as
# many as a count's, not as rich.
RANK_MULT = {"Count": 1.0, "Duke": 2.5, "King": 5.0, "Emperor": 10.0}
# Souls under CHILD_AGE have no purse to put coin in; between that and ADULT_AGE a child has pin
# money only (Argon: 5d a month, for a count's child).
CHILD_AGE, ADULT_AGE, MINOR_D = 7, 16, 5
# A baseborn child (bastard / concubine-born) expects half, and a head may give it (v2.15 F).
BASEBORN_MULT = 0.5
BASEBORN = ("bastard", "concubine_born")
# A remarried widow keeps her dower: the customary third of a spouse's share, from the house that
# widowed her (v2.14: "her dower: the customary third").
DOWER_SHARE = 1.0 / 3.0
# A minor whose own purse covers this many months of his portion lives on his own estate: the
# guardian's roof feeds him and his portion is his own money (v2.15 F: a ward).
WARD_OWN_MONTHS = 12

# The player's levels: the share of what a kinsman expects (a number is a pence figure a month).
SETTING_MULT = {"cut": 0.0, "pin": 0.25, "customary": 1.0, "generous": 1.5}
DEFAULT_SETTING = "customary"
# A figure the player may name is whole pence a month; there is no cap but sanity.
SETTING_MAX_D = 1_000_000

# What an NPC head pays of the expectation: 1 + (compassion - greed)/100 * GEN_SPREAD + a means term
# (the household-by-means scale, wscale 1.0 = a customary hall). A miser (-1.0 on the axis) pays
# 0.70, a generous soul 1.30; a lord whose means are a third of a hall pays 0.3 less again.
GEN_SPREAD = 0.30
MEANS_SPREAD, MEANS_LO, MEANS_HI = 0.5, -0.30, 0.15
PAY_MULT_MAX = 1.6

# A kinsman's mood: what he receives (portion + wage + gifts) against what he expects.
GRATEFUL_AT, CONTENT_AT, AGGRIEVED_BELOW = 1.25, 0.80, 0.50
# Opinion of the head moved each month by the mood (small, keyed by the month: the same pattern as
# wages_pay.ARREARS_OPINION).
MOOD_OPINION = {"grateful": 1, "content": 0, "pinched": -1, "aggrieved": -2}

# The last month's step, for the probes and the perf notes: {"mkey", "houses", "paid_d", "ms"}.
LAST_MONTH = {}

REASON_LANDLESS = "a house without land"
REASON_CLERGY = "in holy orders: the holy house keeps him"
REASON_OUTLAW = "an outlaw: cut off by law"
REASON_CHILD = "too young for a purse"
REASON_OWN = "lives on his own estate"
REASON_OUT = "married into another house"
REASON_COVERED = "her husband draws for them both"

_RANK_KIND = {"spouse": 0, "kin": 1, "widow": 2}


def _rows(conn, q, p=None):
    res = conn.execute(q, p or {})
    out = []
    while res.has_next():
        out.append(res.get_next())
    return out


# ---------------------------------------------------------------------------
# The line walk (pure) - the ONE ancestor/descendant walk both the bulk book and house_head_of use
# ---------------------------------------------------------------------------

def line_of(up, down, start, max_up=MAX_UP, max_down=MAX_DOWN, max_d=MAX_DIST):
    """{soul: (k, j)}: every soul reached from `start` by going UP k generations (through the dead:
    `up(x)` / `down(x)` return parents / children dead or alive) and DOWN j from that ancestor, with
    the shortest (k + j) kept. `start` is not in the answer. Deterministic (sorted frontiers)."""
    ancestors = {start: 0}
    frontier = [start]
    for k in range(1, max_up + 1):
        nxt = []
        for x in sorted(frontier):
            for p in sorted(up(x)):
                if p not in ancestors:
                    ancestors[p] = k
                    nxt.append(p)
        frontier = nxt
    found = {}

    def _rec(s, k, j):
        if s == start:
            return
        cur = found.get(s)
        if cur is None or (k + j, k, j) < (cur[0] + cur[1], cur[0], cur[1]):
            found[s] = (k, j)

    for a, k in sorted(ancestors.items()):
        _rec(a, k, 0)
        level, seen = [a], {a}
        for j in range(1, max_down + 1):
            if k + j > max_d:
                break
            nxt = []
            for x in sorted(level):
                for c in sorted(down(x)):
                    if c not in seen:
                        seen.add(c)
                        nxt.append(c)
                        _rec(c, k, j)
            level = nxt
    return found


_NONE = {}


def _graph(conn):
    """The kin index: the pass memo's snapshot inside a daily pass, else built here (the same
    function, called around the memo)."""
    from db import kin
    g = kin.graph(conn)
    if g is None:
        raw = getattr(kin.graph, "__wrapped__", None)
        g = raw(conn) if raw else None
    return g


def _updown(g):
    def up(x):
        return set(g.pp.get(x, _NONE)) | set(g.cc.get(x, _NONE))

    def down(x):
        return set(g.pc.get(x, _NONE)) | set(g.cp.get(x, _NONE))
    return up, down


@pass_memo.snapshot("portions.heads", r"HOLDS_TITLE|TitleNode|is_dead|\btier\b|\bgold\b|\bname\b|\broles\b")
def _heads_snap(conn):
    return _heads_read(conn)


def _heads(conn):
    """{holder cid: {"name", "title" (his top title id), "tier" (its tier), "roles", "gold"}} for every
    living titleholder; the top title is the highest tier then the greatest id, as the month's
    account picks it."""
    snap = _heads_snap(conn)
    return snap if snap is not None else _heads_read(conn)


def _heads_read(conn):
    out = {}
    for hid, name, roles, tid, tier, gold in _rows(
            conn, "MATCH (h:Character)-[:HOLDS_TITLE]->(t:TitleNode) "
                  "WHERE coalesce(h.is_dead, false) = false "
                  "RETURN h.id, h.name, h.roles, t.id, coalesce(t.tier, 'Count'), coalesce(t.gold, 0) "
                  "ORDER BY h.id, t.id"):
        cur = out.get(hid)
        if cur is None or (TIER_ORDER.get(tier, 0), tid) > (TIER_ORDER.get(cur["tier"], 0), cur["title"]):
            out[hid] = {"name": name or "", "title": tid, "tier": tier or "Count",
                        "roles": [str(r) for r in (roles or [])], "gold": int(gold)}
    return out


def house_head_of(conn, cid):
    """(head cid, reason) of the house `cid` belongs to. A titleholder is his own head; otherwise the
    nearest living titleholder of his line (see the module docstring); ('', 'a house without land')
    when there is none. Deterministic. The single-soul form of the bulk book's choice."""
    heads = _heads(conn)
    if cid in heads:
        return cid, ""
    g = _graph(conn)
    if g is None:
        return "", REASON_LANDLESS
    up, down = _updown(g)
    best = None
    for sp in g.mar.get(cid, ()):
        if sp in heads and sp not in g.dead:
            key = (0, 0, -TIER_ORDER.get(heads[sp]["tier"], 0), sp)
            best = key if best is None or key < best else best
    for h, (k, j) in line_of(up, down, cid).items():
        if h in heads and h not in g.dead:
            key = (k + j, 1, -TIER_ORDER.get(heads[h]["tier"], 0), h)
            best = key if best is None or key < best else best
    if best is None:
        return "", REASON_LANDLESS
    return best[3], ""


def blood_house_head_of(conn, cid):
    """(head cid, reason) of the house `cid` was BORN into: house_head_of with cid's own marriage
    links stripped. house_head_of puts a spouse first (a wife's house is her husband's), so after a
    divorce - or for khul' and the road home - it would hand back the husband. Here only the line of
    blood counts: a titleholder is his own head, else the nearest living titleholder walking up and down
    the parent/child edges (the same line_of walk, the same tie-break, no `g.mar`). ('', 'a house without
    land') when there is none. Deterministic."""
    heads = _heads(conn)
    if cid in heads:
        return cid, ""
    g = _graph(conn)
    if g is None:
        return "", REASON_LANDLESS
    up, down = _updown(g)
    best = None
    for h, (k, j) in line_of(up, down, cid).items():
        if h in heads and h not in g.dead:
            key = (k + j, 1, -TIER_ORDER.get(heads[h]["tier"], 0), h)
            best = key if best is None or key < best else best
    if best is None:
        return "", REASON_LANDLESS
    return best[3], ""


# ---------------------------------------------------------------------------
# Words
# ---------------------------------------------------------------------------

_REL_WORDS = {
    (0, 1): ("son", "daughter"), (0, 2): ("grandson", "granddaughter"),
    (0, 3): ("great-grandson", "great-granddaughter"),
    (1, 0): ("father", "mother"), (2, 0): ("grandfather", "grandmother"),
    (3, 0): ("great-grandfather", "great-grandmother"),
    (1, 1): ("brother", "sister"), (1, 2): ("nephew", "niece"), (2, 1): ("uncle", "aunt"),
    (2, 2): ("cousin", "cousin"), (1, 3): ("great-nephew", "great-niece"),
    (3, 1): ("great-uncle", "great-aunt"),
}


def relation_word(k, j, gender):
    """What a soul found at (k up, j down) from a head is TO that head: 'brother', 'mother'."""
    w = _REL_WORDS.get((k, j)) or ("kinsman", "kinswoman")
    return w[1] if str(gender).lower().startswith("f") else w[0]


def _rel_key(k, j, is_heir, gender):
    if (k, j) == (0, 1):
        if is_heir:
            return "heir"
        return "daughter" if str(gender).lower().startswith("f") else "younger_son"
    if j == 0:
        return "parent"
    if (k, j) == (1, 1):
        return "sibling"
    if j == 1 and k in (2, 3):
        return "uncle"
    return "cousin"


def _age(dob, d):
    if dob is None or d is None:
        return None
    try:
        if hasattr(dob, "date"):
            dob = dob.date()
        return max(0, (d - dob).days // 365)
    except Exception:
        return None


# ---------------------------------------------------------------------------
# The bulk read: every head's kin and what each expects
# ---------------------------------------------------------------------------

def read_book(conn, state, d, wages=None, only=None):
    """One read of the whole world's houses -> {"d", "plans": {head: plan}, "no_head": {cid: reason}}.

    `wages` is {cid: pence}: what a soul draws as wages this month (wages_pay's book), counted against
    his portion. It may instead be {cid: {employer cid: pence}}: then only the wage paid by the soul's OWN
    house head counts, a brother serving another lord is paid by that lord and still draws his portion from
    home (v2.14 #3 "each station pays its own man"; review comb b6). `only` limits the plans built to those
    heads (the kin of EVERY head are still found, so a soul is assigned to his nearest house).

    A plan: {"head", "name", "title", "tier", "is_player", "temper" (-1..1, compassion less greed),
    "kin": {cid: entry}}. An entry: {"cid", "name", "gender", "relation", "rel_key", "kind" (spouse /
    kin / widow), "k", "j", "expected" (pence a month, 0 when he draws none), "wage", "reason" ('' when
    he draws), "age"}."""
    wages = wages or {}
    if d is None:
        from db import econ as _econ
        d = _econ.world_date(conn)[1]
    heads = _heads(conn)
    book = {"d": d, "plans": {}, "no_head": {}}
    g = _graph(conn)
    if not heads or g is None:
        return book
    up, down = _updown(g)
    try:
        souls = {r[0]: r for r in _rows(
            conn, "MATCH (c:Character) WHERE coalesce(c.is_dead, false) = false "
                  "RETURN c.id, c.name, c.gender, c.dob, coalesce(c.is_noble, false), c.roles, "
                  "coalesce(c.birth_status, 'legitimate'), coalesce(c.outlawed, false), "
                  "coalesce(c.gold, 0) ORDER BY c.id")}
    except Exception as exc:
        print(f"[portions] souls unread: {exc}")
        return book
    widows = []
    try:
        widows = [(a, b) for a, b in _rows(
            conn, "MATCH (w:Character)-[:WIDOW_OF]->(x:Character) RETURN w.id, x.id ORDER BY w.id, x.id")]
    except Exception:
        widows = []              # the lazy table: a world with no widow yet has no WIDOW_OF
    from db import temperament
    npc_heads = sorted(h for h in heads if h in souls)
    vals = temperament.values_for(conn, npc_heads)

    # --- candidates: for each head, the souls of his line
    cand = {}                    # soul -> list of (dist, kind_rank, -tier, head, kind, k, j, via)
    for h in sorted(heads):
        tier_n = TIER_ORDER.get(heads[h]["tier"], 0)
        for sp in sorted(g.mar.get(h, ())):
            if sp in souls and sp not in heads:
                cand.setdefault(sp, []).append((0, 0, -tier_n, h, "spouse", 0, 0, ""))
        for s, (k, j) in line_of(up, down, h).items():
            if s in souls and s not in heads:
                cand.setdefault(s, []).append((k + j, 1, -tier_n, h, "kin", k, j, ""))
    for w, x in widows:
        if w not in souls or w in heads:
            continue
        for h, (k, j) in line_of(up, down, x).items():
            if h in heads and h in souls:
                cand.setdefault(w, []).append((k + j, 2, -TIER_ORDER.get(heads[h]["tier"], 0),
                                               h, "widow", k, j, x))
    best = {s: min(v) for s, v in cand.items()}

    # the eldest living trueborn child of a head is his heir
    kids = {}
    for s, b in sorted(best.items()):
        if b[4] == "kin" and (b[5], b[6]) == (0, 1) and souls[s][6] not in BASEBORN:
            kids.setdefault(b[3], []).append(s)
    heir_of = {}
    for h, lst in kids.items():
        lst.sort(key=lambda s: (souls[s][3] is None, souls[s][3] or datetime.date.max, s))
        heir_of[h] = lst[0]

    from db import death_engine
    from db.schedule_model import CLERGY_ROLES
    plans = book["plans"]
    keep = set(only) if only else None
    for h in sorted(heads):
        if keep is not None and h not in keep:
            continue
        v = vals.get(h) or {}
        plans[h] = {"head": h, "name": heads[h]["name"], "title": heads[h]["title"],
                    "tier": heads[h]["tier"], "is_player": "Player" in heads[h]["roles"],
                    "gender": souls[h][2] if h in souls else "",
                    "temper": max(-2.0, min(2.0, (int(v.get("compassion", 0)) - int(v.get("greed", 0))) / 100.0)),
                    "kin": {}}

    def _house_of(cid):
        b = best.get(cid)
        return b[3] if b else None

    for s in sorted(souls):
        if s in heads:
            continue
        _id, name, gender, dob, noble, roles, bstat, outlawed, gold = souls[s]
        b = best.get(s)
        if b is None:
            if noble:
                book["no_head"][s] = REASON_LANDLESS
            continue
        _dist, _kr, _nt, h, kind, k, j, via = b
        if h not in plans:
            continue
        # a commoner is a kinsman only of the head's own household line (a spouse, a child)
        if not noble and not (kind == "spouse" or (k, j) in ((0, 1), (1, 0))):
            continue
        roles = [str(r) for r in (roles or [])]
        age = _age(dob, d)
        ent = {"cid": s, "name": name or "", "gender": gender or "", "relation": "", "rel_key": "",
               "kind": kind, "k": k, "j": j, "expected": 0, "wage": _wage_from(wages, s, h),
               "reason": "", "age": age}
        if kind == "spouse":
            ent["relation"] = "husband" if str(gender).lower().startswith("m") else "wife"
            ent["rel_key"] = "spouse"
        elif kind == "widow":
            ent["relation"] = "widow"
            ent["rel_key"] = "spouse"
        else:
            ent["relation"] = relation_word(k, j, gender)
            ent["rel_key"] = _rel_key(k, j, heir_of.get(h) == s, gender)
        mates = sorted(set(g.mar.get(s, ())) - g.dead)
        reason = ""
        if set(roles) & CLERGY_ROLES:
            reason = REASON_CLERGY
        elif outlawed:
            reason = REASON_OUTLAW
        elif age is not None and age < CHILD_AGE:
            reason = REASON_CHILD
        elif kind == "kin" and str(gender).lower().startswith("f") and mates:
            mate_house = _house_of(mates[0])
            reason = REASON_COVERED if mate_house == h else REASON_OUT
        if not reason and bstat == "bastard" and death_engine.is_secret_lover_child(conn, s):
            continue                                  # a line on the book would publish the secret
        if not reason:
            base = EXPECTED_D[ent["rel_key"]]
            if kind == "widow" and mates:
                base = EXPECTED_D["spouse"] * DOWER_SHARE       # remarried: her dower stays hers
                ent["relation"] = "widow, remarried"
            rank = RANK_MULT.get(plans[h]["tier"], 1.0)
            exp = base * rank
            if bstat in BASEBORN:
                exp *= BASEBORN_MULT
            if age is not None and age < ADULT_AGE:
                exp = min(exp, MINOR_D * rank)
                if int(gold) >= WARD_OWN_MONTHS * max(1, int(round(exp))):
                    reason = REASON_OWN
            ent["expected"] = 0 if reason else max(1, int(round(exp)))
        ent["reason"] = reason
        plans[h]["kin"][s] = ent
    return book


def _wage_from(wages, cid, head):
    """The wage `cid` draws that counts against his portion from `head`: a plain {cid: pence} is all of
    it; a {cid: {employer: pence}} counts only what `head`, his own house head, pays."""
    w = wages.get(cid, 0)
    if isinstance(w, dict):
        return int(w.get(head, 0))
    return int(w or 0)


def landless_kinsmen(conn, head, d=None, state=None, wages=None):
    """The seam for the castellan pick (scarcity v2.17): the head's eligible landless kinsmen, each
    {cid, name, relation, rel_key, gender, age, expected} with his expectation in pence a month,
    nearest the head first (a younger son, then a brother, an uncle, a cousin), id for ties. Only
    those who would draw a portion: no monk, outlaw, child or married-out daughter."""
    book = read_book(conn, state or {}, d, wages=wages, only=[head])
    plan = (book["plans"].get(head) or {"kin": {}})
    order = {"heir": 0, "younger_son": 1, "sibling": 2, "uncle": 3, "daughter": 4, "parent": 5,
             "spouse": 6, "cousin": 7}
    rows = [e for e in plan["kin"].values() if not e["reason"] and e["expected"] > 0
            and e["kind"] == "kin" and str(e["gender"]).lower().startswith("m")]
    rows.sort(key=lambda e: (order.get(e["rel_key"], 9), e["k"] + e["j"], e["cid"]))
    return [{"cid": e["cid"], "name": e["name"], "relation": e["relation"], "rel_key": e["rel_key"],
             "gender": e["gender"], "age": e["age"], "expected": e["expected"]} for e in rows]


# ---------------------------------------------------------------------------
# The month's settlement
# ---------------------------------------------------------------------------

def new_out(player_cid=None):
    """The month's running tally: credits to souls' purses, what each head spent, the opinion moves,
    the player's record (his own kin, and what he receives as someone's kinsman)."""
    return {"credits": {}, "spent": {}, "opinion": [], "rows": [], "received": [], "cut": [],
            "player": player_cid, "ms": 0.0}


def promote(state):
    """The 1st-of-month account: settings named since the last account bind now."""
    nxt = state.get("portions_next")
    if isinstance(nxt, dict) and nxt:
        cur = state.setdefault("portions", {})
        if not isinstance(cur, dict):
            cur = state["portions"] = {}
        for cid, val in sorted(nxt.items()):
            cur[cid] = val
    state["portions_next"] = {}


def setting_of(state, cid, nxt=False):
    """The player's setting for a kinsman: his own, else the house-wide '*', else customary. With
    `nxt`, what the next account will use (a pending change over the standing one)."""
    cur = state.get("portions") if isinstance(state.get("portions"), dict) else {}
    pend = state.get("portions_next") if isinstance(state.get("portions_next"), dict) else {}
    srcs = ([pend] if nxt else []) + [cur]
    for src in srcs:
        if cid in src:
            return src[cid]
    for src in srcs:
        if "*" in src:
            return src["*"]
    return DEFAULT_SETTING


def _setting_pence(setting, expected):
    if isinstance(setting, bool):
        return expected
    if isinstance(setting, (int, float)):
        return max(0, int(setting))
    return int(round(expected * SETTING_MULT.get(str(setting), 1.0)))


def pay_mult(plan, wscale=1.0):
    """What an NPC head pays of the expectation: his temperament and his means (never what they
    expect)."""
    means = max(MEANS_LO, min(MEANS_HI, (float(wscale) - 1.0) * MEANS_SPREAD))
    return max(0.0, min(PAY_MULT_MAX, 1.0 + float(plan["temper"]) * GEN_SPREAD + means))


def quote(plan, state, wscale=1.0, nxt=False, gifts=None):
    """[(entry, intended pence, due pence)] for the kin who draw, by id. `intended` is what the head
    means to give; `due` is the part the house pays after the kinsman's own wage."""
    rows = []
    mult = None if plan["is_player"] else pay_mult(plan, wscale)
    for cid in sorted(plan["kin"]):
        e = plan["kin"][cid]
        if not e["expected"]:
            continue
        if plan["is_player"]:
            inten = _setting_pence(setting_of(state, cid, nxt), e["expected"])
        else:
            inten = int(round(e["expected"] * mult))
        rows.append((e, inten, max(0, inten - int(e["wage"]))))
    return rows


def total_due(plan, state, wscale=1.0, nxt=False):
    return sum(r[2] for r in quote(plan, state, wscale, nxt))


def mood_of(expected, got):
    """('grateful' | 'content' | 'pinched' | 'aggrieved') for what a kinsman receives against what
    he expects."""
    if expected <= 0:
        return "content"
    ratio = float(got) / float(expected)
    if ratio >= GRATEFUL_AT:
        return "grateful"
    if ratio >= CONTENT_AT:
        return "content"
    if ratio >= AGGRIEVED_BELOW:
        return "pinched"
    return "aggrieved"


def settle(plan, avail, state, mkey, out, wscale=1.0):
    """Pay the head's kin out of `avail` pence (his chest, or what the waterfall left). Divides what
    it can among them in proportion to their dues; a short chest pays less to all. Returns the pence
    PAID: the caller debits exactly that, and `out` carries the credits, so debit == credit to the
    penny. Opinion follows the mood: what a man receives (portion, wage, gifts in person) against
    what he expects."""
    t0 = time.perf_counter()
    rows = quote(plan, state, wscale)
    gifts = state.get("portion_gifts") if isinstance(state.get("portion_gifts"), dict) else {}
    total = sum(r[2] for r in rows)
    pay = min(max(0, int(avail)), total)
    got = {}
    if total and pay >= total:
        got = {r[0]["cid"]: r[2] for r in rows}
    elif total:
        left = pay
        for e, _i, due in rows:
            got[e["cid"]] = due * pay // total
            left -= got[e["cid"]]
        for e, _i, due in rows:                          # the penny left over goes man by man
            if left <= 0:
                break
            if got[e["cid"]] < due:
                got[e["cid"]] += 1
                left -= 1
    spent = sum(got.values())
    head = plan["head"]
    for e, inten, due in rows:
        cid = e["cid"]
        paid = int(got.get(cid, 0))
        if paid:
            out["credits"][cid] = out["credits"].get(cid, 0) + paid
        gift = int((gifts.get(cid) or {}).get("d", 0)) if isinstance(gifts.get(cid), dict) else 0
        received = paid + int(e["wage"]) + (gift if plan["is_player"] else 0)
        mood = mood_of(e["expected"], received)
        delta = MOOD_OPINION[mood]
        if delta:
            out["opinion"].append((cid, head, delta))
        if plan["is_player"]:
            st = setting_of(state, cid)
            out["rows"].append({
                "cid": cid, "name": e["name"], "relation": e["relation"], "expected_d": int(e["expected"]),
                "wage_d": int(e["wage"]), "intended_d": int(inten), "paid_d": paid,
                "gift_d": gift, "owed_d": max(0, int(e["expected"]) - received), "mood": mood,
                "setting": st})
            if st == "cut":
                out["cut"].append((cid, head))
        if cid == out.get("player") and not plan["is_player"]:
            out["received"].append({
                "from_cid": head, "from": plan["name"], "relation": head_is_to(plan, e),
                "paid_d": paid, "expected_d": int(e["expected"]), "wage_d": int(e["wage"]), "mood": mood})
    if spent:
        out["spent"][head] = out["spent"].get(head, 0) + spent
    out["ms"] += (time.perf_counter() - t0) * 1000.0
    return spent


def head_is_to(plan, e):
    """What the head is TO the kinsman `e` ('your brother' from the kinsman's side is 'brother'): the
    relation read the other way round."""
    male = not str(plan.get("gender") or "m").lower().startswith("f")
    if e["kind"] == "spouse":
        return "husband" if male else "wife"
    if e["kind"] == "widow":
        return "late husband's house"
    return relation_word(e["j"], e["k"], plan.get("gender") or "m")


def finish(state, out, mkey, player_holder=None):
    """Store the player's record of the month (the household view reads it), spend the gifts counted
    in it and remember whom he has cut off."""
    if player_holder is not None:
        state["portion_book"] = {"mkey": mkey, "holder": player_holder,
                                 "rows": sorted(out["rows"], key=lambda r: r["cid"])}
    if out.get("player"):
        state["portion_received"] = {"mkey": mkey,
                                     "rows": sorted(out["received"], key=lambda r: (r["from_cid"]))}
    state["portion_gifts"] = {}
    # the cut-off remember it: once per cut (cleared when the setting is mended)
    noted = state.setdefault("portion_cut_noted", {})
    cut_now = {f"{c}|{h}" for c, h in out["cut"]}
    for k_ in sorted(set(noted) - cut_now):
        noted.pop(k_, None)
    fresh = []
    for c, h in sorted(out["cut"]):
        k_ = f"{c}|{h}"
        if k_ not in noted:
            noted[k_] = mkey
            fresh.append((c, h))
    out["fresh_cut"] = fresh


def credit_stmts(out):
    """The month's one batched write: every kinsman's purse, in one statement."""
    rows = [{"id": c, "d": int(v)} for c, v in sorted(out["credits"].items()) if int(v) > 0]
    if not rows:
        return []
    return [("UNWIND $rows AS r MATCH (c:Character {id: r.id}) "
             "SET c.gold = coalesce(c.gold, 0) + r.d", {"rows": rows})]


def apply_after_commit(conn, out, d):
    """After the month's commit: the opinion moves (one read, two batched writes) and the memory a
    kinsman keeps of being cut off (one fixed line each, once). Never inside the transaction."""
    t0 = time.perf_counter()
    moves = {}
    for a, b, dl in out["opinion"]:
        moves[(a, b)] = moves.get((a, b), 0) + int(dl)
    moves = {k: v for k, v in moves.items() if v}
    if moves:
        try:
            a_ids = sorted({a for a, _ in moves})
            b_ids = sorted({b for _, b in moves})
            have = {}
            for a, b, sc in _rows(conn, "MATCH (a:Character)-[r:OPINION_OF]->(b:Character) "
                                        "WHERE a.id IN $a AND b.id IN $b RETURN a.id, b.id, r.score",
                                  {"a": a_ids, "b": b_ids}):
                have[(a, b)] = int(sc or 0)
            upd, new = [], []
            for (a, b), dl in sorted(moves.items()):
                if (a, b) in have:
                    upd.append({"a": a, "b": b, "s": max(-100, min(100, have[(a, b)] + dl))})
                else:
                    new.append({"a": a, "b": b, "s": max(-100, min(100, dl))})
            if upd:
                conn.execute("UNWIND $rows AS r MATCH (a:Character {id: r.a})-[e:OPINION_OF]->"
                             "(b:Character {id: r.b}) SET e.score = r.s", {"rows": upd})
            if new:
                conn.execute("UNWIND $rows AS r MATCH (a:Character {id: r.a}), (b:Character {id: r.b}) "
                             "CREATE (a)-[:OPINION_OF {score: r.s}]->(b)", {"rows": new})
        except Exception as exc:
            print(f"[portions] opinion moves skipped: {exc}")
    fresh = out.get("fresh_cut") or []
    if fresh:
        try:
            from db import memory_gen
            names = {c: n for c, n in _rows(conn, "MATCH (c:Character) WHERE c.id IN $i RETURN c.id, c.name",
                                            {"i": sorted({h for _, h in fresh})})}
            now_min = d.toordinal() * 1440 + 480
            for c, h in fresh:
                memory_gen.write_moment(conn, c, f"{names.get(h, 'The head of my house')} stopped my "
                                                 "portion, and I have not forgotten it.", 5, now_min,
                                        about_id=h)
        except Exception as exc:
            print(f"[portions] cut-off memory skipped: {exc}")
    out["ms"] += (time.perf_counter() - t0) * 1000.0
    if LAST_MONTH:
        LAST_MONTH["ms"] = round(out["ms"], 1)


# ---------------------------------------------------------------------------
# The player's hand and the household view
# ---------------------------------------------------------------------------

def _valid_setting(setting):
    if isinstance(setting, bool):
        return None
    if isinstance(setting, (int, float)):
        v = int(setting)
        return v if 0 <= v <= SETTING_MAX_D else None
    s = str(setting).strip().lower()
    if s in SETTING_MULT:
        return s
    try:
        v = int(s)
        return v if 0 <= v <= SETTING_MAX_D else None
    except ValueError:
        return None


def _player_plan(conn, state, pid, d):
    book = read_book(conn, state, d)
    return book, book["plans"].get(pid)


def set_setting(conn, state, pid, cid, setting, d):
    """Queue a setting for a kinsman ('*' = the whole house): it binds at the next account. Returns
    the ok/reason envelope and mutates `state` (the caller saves it)."""
    val = _valid_setting(setting)
    if val is None:
        return {"ok": False, "reason": "no such portion"}
    _book, plan = _player_plan(conn, state, pid, d)
    if plan is None:
        return {"ok": False, "reason": "you hold no house to keep"}
    if cid != "*" and cid not in plan["kin"]:
        return {"ok": False, "reason": "they are not of your house"}
    nxt = state.setdefault("portions_next", {})
    cur = state.get("portions") if isinstance(state.get("portions"), dict) else {}
    # '*' is the whole house: it names every kinsman too, so a standing choice of one does not outlive it
    targets = ["*"] + sorted(plan["kin"]) if cid == "*" else [cid]
    for t in targets:
        standing = cur.get(t, cur.get("*", DEFAULT_SETTING))
        if val == standing:
            nxt.pop(t, None)       # mended back to what stands: nothing queued
        else:
            nxt[t] = val
    return {"ok": True, "setting": val, "binds": "next account",
            "note": "The steward notes it; the portion changes at the next account."}


def gift(conn, state, pid, cid, amount, source, d):
    """A one-shot gift: coin moves at once, from his purse or his chest, and counts toward that
    kinsman's month. Returns the ok/reason envelope; mutates `state` (the caller saves it)."""
    from db import purse
    try:
        amount = int(amount)
    except (TypeError, ValueError):
        return {"ok": False, "reason": "a sum must be named"}
    if amount <= 0:
        return {"ok": False, "reason": "a sum must be named"}
    book, plan = _player_plan(conn, state, pid, d)
    if plan is None:
        return {"ok": False, "reason": "you hold no house to keep"}
    ent = plan["kin"].get(cid)
    if ent is None:
        return {"ok": False, "reason": "they are not of your house"}
    if source == "chest":
        src = (purse.TITLE, plan["title"])
    elif source == "purse":
        src = (purse.CHAR, pid)
    else:
        return {"ok": False, "reason": "from the purse or the chest"}
    moved = purse.transfer(conn, src, (purse.CHAR, cid), amount, f"A gift to {ent['name']}")
    if moved <= 0:
        return {"ok": False, "reason": "there is not so much there"}
    g = state.setdefault("portion_gifts", {})
    cur = g.get(cid) if isinstance(g.get(cid), dict) else {"d": 0}
    cur["d"] = int(cur.get("d", 0)) + int(moved)
    g[cid] = cur
    # A gift from the book is the same favour as coin given by hand in talk: ONE door
    # (supports.note_gift) records the `gift` deed, the kinsman learns it, and the deed's glad
    # reaction and the Generous judgement move his regard now - not only the month's mood at the
    # next account (user question 10-25: does giving coin affect their opinion?).
    try:
        from db import supports as _supports
        _supports.note_gift(conn, pid, cid, moved)
    except Exception as exc:
        print(f"[portions] gift unnoted: {exc}")
    return {"ok": True, "moved_d": int(moved), "moved_s": fm.fmt_lsd(int(moved)),
            "note": f"A gift to {ent['name']}."}


def _where(conn, plan, cids, seat):
    """{cid: 'at your table' | 'at <place>'}: the soul's real place, in one set query."""
    out = {}
    if not cids:
        return out
    try:
        loc = {}
        for c, lid, nm in _rows(conn, "MATCH (k:Character)-[:LOCATED_IN]->(l:LocationNode) "
                                      "WHERE k.id IN $k RETURN k.id, l.id, l.name ORDER BY k.id, l.id",
                                {"k": sorted(cids)}):
            loc.setdefault(c, (lid, nm))
        home = {c: h for c, h in _rows(conn, "MATCH (k:Character) WHERE k.id IN $k "
                                             "RETURN k.id, coalesce(k.home_id, '')", {"k": sorted(cids)})}
        under = set()
        if seat:
            under.add(seat)
            for (lid,) in _rows(conn, "MATCH (f:LocationNode {id: $f})-[:CONTAINS*1..6]->(l:LocationNode) "
                                      "RETURN l.id ORDER BY l.id", {"f": seat}):
                under.add(lid)
        hnames = {}
        hids = sorted({h for h in home.values() if h and h not in under})
        if hids:
            for lid, nm in _rows(conn, "MATCH (l:LocationNode) WHERE l.id IN $i RETURN l.id, l.name",
                                 {"i": hids}):
                hnames[lid] = nm
        for c in cids:
            here = loc.get(c)
            if here and here[0] in under:
                out[c] = "at your table"
            elif here and here[1]:
                out[c] = f"at {here[1]}"
            elif home.get(c) in under and home.get(c):
                out[c] = "at your table"
            elif hnames.get(home.get(c)):
                out[c] = f"at {hnames[home[c]]}"
            else:
                out[c] = "away"
    except Exception as exc:
        print(f"[portions] places unread: {exc}")
    return out


def _live_wages(conn, state, pid, seat):
    """{cid: pence} the player's house pays its people NOW, counted against the kin's portions in the view.
    The last account's book held only what was struck then (empty on day 0, stale after a council or castellan
    change this month), so the household's bill is read afresh (wages_pay.read_book, one spec for the
    player's house); the souls a CHARGE of the account paid (the retinue's knights, the envoys) are not on
    the household's bill and stay as the last account recorded them; a castellan draws the officer wage.
    Only the player's own house is read, so every wage here is his own - the portion's other half of
    review comb b6 (a foreign lord's wage never offsets a portion from home) lives in `read_book`."""
    wb = state.get("wage_book") if isinstance(state.get("wage_book"), dict) else {}
    old = {p["cid"]: p for p in (wb.get("paid") or [])} if wb.get("holder") == pid else {}
    wages = {c: int(p.get("due_d") or 0) for c, p in old.items() if p.get("kind") in ("knight", "envoy")}
    try:
        from db import wages_pay
        head = _heads(conn).get(pid)
        if head is None:
            return {c: int(p.get("due_d") or 0) for c, p in old.items()}
        spec = {"holder": pid, "title": head["title"], "is_player": True,
                "tier_n": fm.HOUSEHOLD_TIER.get(head["tier"], 2), "seat": seat or "", "county": "",
                "line": {}, "knights_billed": True, "guard_delta": 0, "guard_quota": 0, "counties": [],
                "castles": []}
        plan = wages_pay.read_book(conn, state, None, [spec]).get(pid) or {"named": {}}
        for c, e in plan["named"].items():
            wages[c] = wages.get(c, 0) + int(e["due"]) + int(e["line"])
        for rec in (state.get("castellans") or {}).values():
            if isinstance(rec, dict) and rec.get("by") == pid and rec.get("cid"):
                wages[rec["cid"]] = max(wages.get(rec["cid"], 0), int(wages_pay.CASTELLAN_WAGE))
    except Exception as exc:
        print(f"[portions] household wages unread (the last account's book stands): {exc}")
        return {c: int(p.get("due_d") or 0) for c, p in old.items()}
    return wages


def view(conn, state, pid, d, seat=None):
    """The player's kin roll for the Household tab: every kinsman of his house, where he lives, what
    he expects, the setting that stands and the one queued, what he was paid at the last account and
    how he feels about it; what the player himself receives as someone's kinsman. Plain data."""
    wages = {c: {pid: w} for c, w in _live_wages(conn, state, pid, seat).items()}
    book = read_book(conn, state, d, wages=wages)
    plan = book["plans"].get(pid)
    last = state.get("portion_book") if isinstance(state.get("portion_book"), dict) else {}
    last_rows = {r["cid"]: r for r in (last.get("rows") or [])} if last.get("holder") == pid else {}
    kin = []
    total = nxt_total = 0
    if plan:
        quotes = {r[0]["cid"]: r for r in quote(plan, state)}
        nquotes = {r[0]["cid"]: r for r in quote(plan, state, nxt=True)}
        total = sum(r[2] for r in quotes.values())
        nxt_total = sum(r[2] for r in nquotes.values())
        where = _where(conn, plan, list(plan["kin"]), seat)
        pend = state.get("portions_next") if isinstance(state.get("portions_next"), dict) else {}
        gifts = state.get("portion_gifts") if isinstance(state.get("portion_gifts"), dict) else {}
        for cid in sorted(plan["kin"], key=lambda c: (plan["kin"][c]["reason"] != "",
                                                       _KIN_ORDER.get(plan["kin"][c]["rel_key"], 9), c)):
            e = plan["kin"][cid]
            lr = last_rows.get(cid) or {}
            entry = {"cid": cid, "name": e["name"],
                     "relation": f"your {e['relation']}" if e["kind"] != "widow" else "a widow of your house",
                     "where": where.get(cid, "away"), "expected_d": int(e["expected"]),
                     "wage_d": int(e["wage"]), "setting": setting_of(state, cid),
                     "next_setting": (pend.get(cid, pend.get("*")) if (cid in pend or "*" in pend) else None),
                     "paid_d": int(lr.get("paid_d", 0)), "owed_d": int(lr.get("owed_d", 0)),
                     "mood": lr.get("mood") or "content", "reason": e["reason"]}
            # a gift sent since the last account: shown now, with the mood it will make at the next one
            # (settle counts it toward the month: portion + wage + gift against what he expects)
            gift = int((gifts.get(cid) or {}).get("d", 0)) if isinstance(gifts.get(cid), dict) else 0
            entry["gift_d"] = gift
            entry["gift_s"] = fm.fmt_lsd(gift)
            entry["mood_next"] = (mood_of(e["expected"], int((nquotes.get(cid) or (None, 0, 0))[2])
                                          + int(e["wage"]) + gift) if not e["reason"] else "content")
            try:                                           # what he is saving for, and what he went without
                from db import soul_spend
                entry["concerns"] = soul_spend.concerns_of(state, cid)
            except Exception:
                entry["concerns"] = None
            if e["reason"]:
                entry.update({"expected_d": 0, "setting": None, "next_setting": None})
            entry["expected_s"] = fm.fmt_lsd(entry["expected_d"])
            entry["paid_s"] = fm.fmt_lsd(entry["paid_d"])
            kin.append(entry)
    rec = state.get("portion_received") if isinstance(state.get("portion_received"), dict) else {}
    return {"month": last.get("mkey") or "", "kin": kin, "total_d": int(total), "total_s": fm.fmt_lsd(int(total)),
            "next_total_d": int(nxt_total), "next_total_s": fm.fmt_lsd(int(nxt_total)),
            "house_setting": setting_of(state, "*"), "house_setting_next": setting_of(state, "*", nxt=True), "received": list(rec.get("rows") or []),
            "is_head": plan is not None}


_KIN_ORDER = {"spouse": 0, "heir": 1, "younger_son": 2, "daughter": 3, "sibling": 4, "parent": 5,
              "uncle": 6, "cousin": 7}
