"""
faith_spread.py - CONVERSION epic V4b: how a faith is spread, taken and robbed.

Plan: ~/.claude/plans/conversion.md sections 2-C4, 4 (D3), 5 (O3 seizure) and 6. Three small doors in one module:

  O3  ATHEIST SEIZURE OF CHURCH LANDS. A ruler who holds counties whose official faith is rel_atheism (declared by
      himself, P6) may seize those counties' church: purse.CHURCH in full plus SEIZE_REDEEM_PCT of the folk's purse
      (the land's redemption) into his TOP title's chest, by purse.transfer (coin conserved). A large unrest spike in
      each county, the ROBBED faith's fervor +15 (religion_engine.bump_fervor: its white heat, holy war at >= 70,
      comes sooner), every NEIGHBOURING ruler who keeps the robbed faith thinks the seizer -50 less (the one
      OPINION_OF door, religion_mechanics._bump_edge) - once per seizure - and a deed `church_seized` so the world
      hears it by the word. ONCE PER COUNTY: the latch is religion_state["church_seized"][count title id]. The
      player's door is the faith card's `seize_church` act (player_api); an NPC ruler seizes by a keyed monthly rule
      (a Greedy or Ambitious atheist, rare): `month_step`.

  C4  PROSELYTISERS. Souls who spread their faith: the Zealous and the clergy of PROSELYTIZING faiths
      (religion_catalog conversion_stance), weighted by their faith's fervor. A faith that is commonly_secret
      (Cathar) preaches only where it is the county's official faith; a secret_only faith (atheism) and every
      CLOSED faith (the Moon among them, user 11-02) never preach; a soul who keeps a faith in secret never
      preaches (it would expose him: conversion.ask_check refuses him too). Three feet, one rule store:
        - OFF SCREEN (`month_step`): a monthly keyed die per preacher; one soul in his circle (kin and household,
          never the player) is asked by the RULES answer (conversion.rules_answer - never a model) and, if it says
          yes, converts through religion_mechanics.convert_soul.
        - IN THE KEEP, the idle lane: the intent `proselytise` (idle_engine) - `preach_offers` names who may be
          asked, the walk finds him, and on arrival conversion.ask(..., 'present') makes the V3 ask, which the
          target answers in its OWN turn. Inert until Opus writes the intent's offer text (PROSELYTISE_CHOICE_TEXT).
        - IN THE SPAN: the pursuit `proselytise` (span_choice / span_pursuits) - a no-op until Opus adds
          span_tables.PURSUITS['proselytise'] and lists it in NPC_PURSUITS (see `span_ready`).

  O2  CONVERSION THROUGH MARRIAGE. In an ARRANGED cross-faith match (matchmaking._arranged_mover) the spouse who
      MOVES may take the other's faith at the wedding: `on_wedding`. By the V3 RULES answer (zeal - the Zealous
      never - piety, regard, the faiths' tolerance, the spouse's pull); religion_mechanics.convert_soul. The PLAYER
      is never converted by a die: he never moves in an arranged wedding (a ruler or the player is the fixed
      party), and `on_wedding` refuses him outright; his faith changes only by his own chip.

NOTHING HERE WRITES A LINE A SOUL SPEAKS OR A MODEL READS. The strings are refusal reasons and the chips' result
lines (fixed UI narration); the offer text of the idle intent is an empty `# PROMPT (Opus)` constant.

POST-COMMIT ONLY: seizure, conversion and the deeds may run DDL (Kuzu law 4). Every function that saves
religion_state does it outside any transaction (the big-string law).
"""
import datetime

from db import religion
from db import religion_catalog as catalog

ATHEISM = "rel_atheism"

# ---- O3 -------------------------------------------------------------------------------------------------------
SEIZE_REDEEM_PCT = 20             # percent of the county folk's purse paid over as the land's redemption
SEIZE_UNREST = 30                 # unrest, per county seized
SEIZE_OPINION = -50               # neighbouring rulers of the robbed faith, of the seizer, once per seizure
SEIZE_FERVOR = 15                 # the robbed faith hardens
SEIZE_P_MONTH = 0.03              # an Ambitious atheist ruler's monthly chance (keyed)
SEIZE_P_GREEDY = 0.06             # a Greedy one's
SEIZE_KEY = "church_seized"       # religion_state key: {count title id: {day, by, faith, church, folk, top}}

# ---- C4 -------------------------------------------------------------------------------------------------------
PREACH_P_MONTH = 0.06             # a preacher's monthly chance at fervor 50 (scaled by fervor / 50)
PREACH_IDLE_P = 0.35              # the keep: the chance (at fervor 50, per day) the intent is offered at all
PREACH_OFFERS_MAX = 2
PREACH_MIN_AGE_DAYS = 16 * 365
# The idle lane's offer line for the intent `proselytise` (Opus's text, conversion V4b).
PROSELYTISE_CHOICE_TEXT = (
    "- proselytise: seek out {listener_name} and ask them to take the {faith_name} as their own. Name "
    "{listener_name} as your target. The answer is theirs to give; whether they take it or refuse, it is "
    "remembered between you. Answers the zeal of your faith.")
#   Empty = the line is NOT shown to any model (idle_render skips it), so the intent is never chosen.
#   A str.format template filled by idle_render._tail with {listener_name} (the one the soul may ask to take
#   his faith) and {faith_name} (the faith he would ask them to take).
PROSELYTISE_PURSUIT_TEXT = ""     # PROMPT (Opus): span_choice.MENU_TEXTS['proselytise'] lives there; kept for the brief.

_FK = "fs"                        # fin_state key: {"m": month number of the last monthly step}


def _rows(conn, q, p=None):
    return religion._rows(conn, q, p)


def _one(conn, q, p=None):
    return religion._one(conn, q, p)


def _rid(faith):
    return catalog.resolve_id(faith) if faith else ""


def _rm():
    from db import religion_mechanics
    return religion_mechanics


def _today(conn):
    row = _one(conn, "MATCH (g:GameState) RETURN g.current_date")
    return row[0].toordinal() if row and row[0] else 0


def _player(conn):
    from db import word
    return word.player_id(conn) or ""


def _traits(conn, cid):
    row = _one(conn, "MATCH (c:Character {id: $c}) RETURN c.visible_traits, c.hidden_traits", {"c": cid})
    return set((row[0] or []) if row else []) | set((row[1] or []) if row else [])


def _faith_name(rid):
    return (catalog.CATALOG.get(_rid(rid)) or {}).get("name", rid or "")


# ===========================================================================================================
# O3 - the atheist seizure of church lands
# ===========================================================================================================

def _load_latch(conn):
    return dict(_rm()._religion_state(conn).get(SEIZE_KEY) or {})


def _save_latch(conn, add):
    """Persist new latch entries: re-read the column first so a ledger another writer put there since survives
    (religion.reprice_faith writes the same column). Outside any transaction."""
    fresh = _rm()._religion_state(conn)
    store = fresh.setdefault(SEIZE_KEY, {})
    store.update(add)
    _rm()._save_religion_state(conn, fresh)


def robbed_faith(conn, county, tid):
    """The faith the seizure robs: the county's prior church head's faith (clergy_gen.church_head_of) if it is a
    real faith other than atheism, else the non-atheist plurality of the folk tally, else the faith the county
    kept before a policy changed it (faith_policy old_faith), else ''. NEVER county_faith: the county already
    keeps atheism."""
    from db import clergy_gen, faith_policy
    head = clergy_gen.church_head_of(conn, county) if county else None
    if head:
        f = _rid(religion.religion_of(conn, head)[0])
        if f and f != ATHEISM and f in catalog.CATALOG:
            return f
    tally = faith_policy.folk_tally(conn, tid)
    for f in sorted(tally, key=lambda x: (-tally[x], x)):
        if f and f != ATHEISM and f in catalog.CATALOG:
            return f
    rec = faith_policy.record_of(faith_policy.load(conn), tid)
    old = _rid((rec or {}).get("old_faith"))
    return old if old and old != ATHEISM and old in catalog.CATALOG else ""


def seizable(conn, ruler, econ_st=None, latch=None):
    """[{tid, county, name, church, folk, redeem}] - the counties `ruler` holds directly whose official faith is
    atheism, not yet seized, with something in the church purse to take."""
    from db import conversion, econ, faith_policy, purse
    if econ_st is None:
        econ_st = econ.load(conn)
    latch = _load_latch(conn) if latch is None else latch
    out = []
    for county, tid in conversion.held_counties(conn, ruler):
        if tid in latch or faith_policy.official_faith(conn, tid) != ATHEISM:
            continue
        church = purse.balance(conn, (purse.CHURCH, county), econ_st)
        if church <= 0:
            continue
        folk = purse.balance(conn, (purse.FOLK, county), econ_st)
        out.append({"tid": tid, "county": county, "name": faith_policy._county_name(conn, county),
                    "church": church, "folk": folk, "redeem": folk * SEIZE_REDEEM_PCT // 100})
    return out


def seize_check(conn, pid):
    """(why_not | None, detail) for the player's `seize_church` act. detail: {counties: [{tid, county, name,
    church, redeem}], coin: pence the chest would gain}."""
    from db import marriage_player
    ref = marriage_player._regent_guard(conn, pid)
    if ref:
        return ref, {}
    from db import conversion
    held = conversion.held_counties(conn, pid)
    if not held:
        return "you hold no county", {}
    from db import faith_policy
    atheist = [(c, t) for c, t in held if faith_policy.official_faith(conn, t) == ATHEISM]
    if not atheist:
        return "none of your counties keeps unbelief as its faith", {}
    latch = _load_latch(conn)
    rows = seizable(conn, pid, latch=latch)
    if not rows:
        if all(t in latch for _c, t in atheist):
            return "you have already seized the holy house of every such county", {}
        return "the holy houses of your counties hold nothing to seize", {}
    return None, {"counties": [{k: r[k] for k in ("tid", "county", "name", "church", "redeem")} for r in rows],
                  "coin": sum(r["church"] + r["redeem"] for r in rows)}


def seize(conn, ruler, day=None, econ_st=None, fin_state=None):
    """`ruler` seizes the church of every county he holds that qualifies (see `seizable`) in ONE act: for each,
    the church purse in full plus the redemption from the folk's into the ruler's top title chest; unrest +30;
    then, once for the act, the robbed faiths' fervor +15, -50 opinion of him from every neighbouring ruler who
    keeps a robbed faith, and the `church_seized` deed. `econ_st` / `fin_state`: the caller's own dicts inside a
    month pass (the caller saves them); None loads and saves here.
    -> {"ok", "counties": [tid], "coin", "faiths": [robbed faith ids], "opinion": n, "deed"} or {"ok": False, "reason"}."""
    from db import castellans, econ, faith_policy, lieges, purse
    day_ord = _today(conn) if day is None else int(day)
    own_econ = econ_st is None
    if own_econ:
        econ_st = econ.load(conn)
    latch = _load_latch(conn)
    rows = seizable(conn, ruler, econ_st, latch)
    if not rows:
        return {"ok": False, "reason": "there is no holy house of his to seize", "counties": [], "coin": 0}
    top = lieges.top_title(conn, ruler)
    if not top:
        return {"ok": False, "reason": "he holds no title to receive it", "counties": [], "coin": 0}
    new_latch, faiths, total, done = {}, [], 0, []
    own_fin = fin_state is None
    if own_fin:
        from db import finance_engine as fe
        fin_state = fe._load_state(conn)
    for r in rows:
        county, tid = r["county"], r["tid"]
        rob = robbed_faith(conn, county, tid)          # read BEFORE the purses move: the head, the folk
        got_c = purse.transfer(conn, (purse.CHURCH, county), (purse.TITLE, top), r["church"],
                               "church_seized", partial=True, key=f"church_seized|{county}",
                               day_ord=day_ord, econ_st=econ_st)
        got_f = purse.transfer(conn, (purse.FOLK, county), (purse.TITLE, top), r["redeem"],
                               "church_seized_redemption", partial=True, key=f"church_redeem|{county}",
                               day_ord=day_ord, econ_st=econ_st) if r["redeem"] > 0 else 0
        if got_c <= 0 and got_f <= 0:
            continue                                   # the purse emptied under us: no latch, try another day
        total += got_c + got_f
        castellans._bump_county_unrest(conn, fin_state, county, tid, SEIZE_UNREST)
        new_latch[tid] = {"day": day_ord, "by": ruler, "faith": rob, "church": got_c, "folk": got_f, "top": top}
        done.append(tid)
        if rob and rob not in faiths:
            faiths.append(rob)
    if own_econ and new_latch:
        econ.save(conn, econ_st)
    if own_fin and new_latch:
        fe._save_state(conn, fin_state)
    if not new_latch:
        return {"ok": False, "reason": "there is nothing left in the holy house to seize", "counties": [], "coin": 0}
    _save_latch(conn, new_latch)
    # the faiths harden, and their rulers next door remember it
    from db import religion_engine
    for f in faiths:
        religion_engine.bump_fervor(conn, f, SEIZE_FERVOR, "church_seized")
    angry = 0
    if faiths:
        for rc in faith_policy._bordering_rulers(conn, ruler):
            if _rid(religion.religion_of(conn, rc)[0]) in faiths:
                _rm()._bump_edge(conn, rc, ruler, "OPINION_OF", SEIZE_OPINION)
                angry += 1
    deed = _mint_deed(conn, ruler, done, faiths, day_ord)
    return {"ok": True, "counties": done, "coin": total, "faiths": faiths, "opinion": angry, "deed": deed}


def _mint_deed(conn, ruler, tids, faiths, day_ord):
    """`church_seized`: public, the ruler its seizer; his kin and his household know it first, the word carries
    it on (a public deed - see deed_kinds_new)."""
    try:
        from db import life_deeds
        knowers = [k for k in (life_deeds.kin_circle(conn, ruler) + life_deeds._fort_household(conn, ruler))
                   if k and k != ruler]
        return life_deeds.mint(
            conn, "church_seized", ruler, minute=day_ord * 1440 + 10 * 60,
            deed_id=f"deed_church_seized_{life_deeds._h(ruler)}_{day_ord}_{life_deeds._h('|'.join(sorted(tids)))}",
            roles={ruler: "seizer"}, parties=[ruler], knowers=sorted(set(knowers)),
            place_id=life_deeds.location_of(conn, ruler), ref_id=(tids[0] if tids else ""),
            facts=[f"faith:{f}" for f in faiths], allow_player=(ruler,))
    except Exception as exc:
        print(f"[faith_spread] church_seized deed skipped: {exc}")
        return None


def seize_church(conn, pid, day=None):
    """The player's act (player_api POST /api/player/faith/seize_church): `seize` for him, with fixed result
    lines. -> {ok, reason, counties, coin, lines}."""
    why, det = seize_check(conn, pid)
    if why:
        return {"ok": False, "reason": why, "lines": []}
    got = seize(conn, pid, day=(None if day is None else int(day)))
    if not got.get("ok"):
        return {"ok": False, "reason": got.get("reason") or "it could not be done", "lines": []}
    names = ", ".join(c["name"] for c in det["counties"] if c["tid"] in got["counties"])
    try:
        from db import finance_model
        sum_txt = finance_model.fmt_lsd(got["coin"])
    except Exception:
        sum_txt = f"{got['coin']}d"
    got = dict(got)
    got["lines"] = [f"You seize the holy house of {names}: {sum_txt} into your chest."]
    return got


def _npc_seizers(conn, latch):
    """{ruler: [count title ids]} - non-player holders of an atheist, unseized county, in id order."""
    from db import faith_policy
    out = {}
    for tid, cid in _rows(
            conn, "MATCH (c:Character)-[:HOLDS_TITLE]->(t:TitleNode {tier: 'Count'}) "
                  "WHERE coalesce(c.is_dead, false) = false AND NOT 'Player' IN c.roles "
                  "RETURN t.id, c.id ORDER BY t.id, c.id"):
        if tid in latch or faith_policy.official_faith(conn, tid) != ATHEISM:
            continue
        out.setdefault(cid, []).append(tid)
    return out


def npc_seize_month(conn, d_ord, month, econ_st=None, fin_state=None):
    """The NPC rule: a Greedy or Ambitious ruler of an atheist, unseized county seizes by a keyed monthly die
    (rare: SEIZE_P_MONTH, doubled for the Greedy; a Zealous one never). -> [ruler ids who seized]."""
    h01 = religion.h01
    latch = _load_latch(conn)
    seized = []
    for ruler, tids in sorted(_npc_seizers(conn, latch).items()):
        traits = _traits(conn, ruler)
        if "Zealous" in traits or not (traits & {"Greedy", "Ambitious"}):
            continue
        p = SEIZE_P_GREEDY if "Greedy" in traits else SEIZE_P_MONTH
        if h01(f"seize|{ruler}|{month}") >= p:
            continue
        if seize(conn, ruler, day=d_ord, econ_st=econ_st, fin_state=fin_state).get("ok"):
            seized.append(ruler)
    return seized


# ===========================================================================================================
# C4 - the proselytisers
# ===========================================================================================================

_CLERGY = {"words": None}


def _clergy_words():
    if _CLERGY["words"] is None:
        from db import conversion_missions
        _CLERGY["words"] = conversion_missions._clergy_words()
    return _CLERGY["words"]


def stance_of(rid):
    return str(catalog.doctrine(rid, "conversion_stance", "closed") or "closed") if rid else "closed"


def faith_may_preach(rid, here_faith):
    """May a soul of faith `rid`, standing in a county whose official faith is `here_faith`, preach? Only a
    PROSELYTIZING faith; never a secret_only one; a commonly_secret one only where it is the county's own."""
    rid = _rid(rid)
    ent = catalog.CATALOG.get(rid)
    if not ent or ent.get("secret_only") or stance_of(rid) != "proselytizing":
        return False
    if "commonly_secret" in (catalog.doctrine(rid, "special", []) or []):
        return bool(here_faith) and _rid(here_faith) == rid
    return True


def _preacher_ok(rid, secret, roles, traits, here_faith):
    """The pure rule on a row: open faith `rid`, no faith kept in secret, Zealous or clergy, and the faith may
    preach here."""
    if secret or not rid:
        return False
    t = set(traits or [])
    if "Zealous" not in t and not any(str(r).strip().lower() in _clergy_words() for r in (roles or [])):
        return False
    return faith_may_preach(rid, here_faith)


def preacher_faith(conn, cid):
    """The faith `cid` would preach, or '' - a living adult non-player soul who passes `_preacher_ok` where he
    stands."""
    row = _one(conn, "MATCH (c:Character {id: $c})-[:FOLLOWS_RELIGION]->(r:ReligionNode) "
                     "WHERE coalesce(c.is_dead, false) = false AND NOT 'Player' IN c.roles "
                     "OPTIONAL MATCH (c)-[:SECRETLY_FOLLOWS]->(s:ReligionNode) "
                     "RETURN r.id, s.id, c.roles, c.visible_traits, c.hidden_traits, c.dob", {"c": cid})
    if not row:
        return ""
    rid, secret, roles, vis, hid, dob = row
    if not _adult(dob, _today(conn)):
        return ""
    from db import life_deeds
    here = life_deeds.location_of(conn, cid)
    here_faith = religion.county_faith(conn, here) if here else ""
    return _rid(rid) if _preacher_ok(_rid(rid), secret, roles, set(vis or []) | set(hid or []), here_faith) else ""


def _adult(dob, day_ord):
    if dob is None:
        return False
    d = dob.toordinal() if hasattr(dob, "toordinal") else int(dob)
    return day_ord - d >= PREACH_MIN_AGE_DAYS


def fervor_weight(conn, rid):
    """The preacher's keen-ness: his faith's fervor over 50 (a hot faith preaches twice as often as a cool one)."""
    return max(0.0, religion._fervor_of(conn, _rid(rid)) / 50.0)


def preach_ok(conn, preacher, target, day, allow_player=False):
    """May `preacher` ask `target` now? The V3 rules (conversion.ask_check) and not the player - he is never
    asked by a die or a pursuit off screen. `allow_player` is the idle lane's (a preacher in his keep who
    walks up to him and asks: the contract's own surface is his, and he answers by chip)."""
    from db import conversion
    if not target or (target == _player(conn) and not allow_player):
        return False
    return conversion.ask_check(conn, preacher, target, day)[0] is None


def circle_of(conn, cid):
    """The preacher's circle: his close kin and the household under his roof, living, the player out."""
    from db import life_deeds
    pid = _player(conn)
    ids = set(life_deeds.kin_circle(conn, cid)) | set(life_deeds._fort_household(conn, cid))
    return sorted(i for i in ids if i and i != cid and i != pid)


def player_keep(conn):
    """The location ids of the PLAYER's own keep (his seat and everything under it): a soul standing
    there is asked on screen (the idle lane's / the span's conversion.ask, the soul's own turn), never
    turned by the off-screen monthly rules answer. A set; empty when he has no seat."""
    try:
        from db import conversion_missions as cm, officer_missions as om
        pid = _player(conn)
        seat = om._seat_fort(conn, pid) if pid else ""
        return cm._descend(conn, seat) if seat else set()
    except Exception as exc:
        print(f"[faith_spread] player keep unread: {exc}")
        return set()


def preach_off_screen(conn, cid, rid, day_ord, month, keep=None):
    """One preacher's month: pick one soul of his circle by a keyed die, put the V3 RULES answer to him
    (conversion.rules_answer), convert on yes. A soul in the player's own keep is not turned here (see
    player_keep). -> the converted soul's id or ''."""
    from db import conversion
    keep = player_keep(conn) if keep is None else keep
    t = first_askable(conn, cid, month, day_ord, keep)
    if not t:
        return ""
    ans, _why = conversion.rules_answer(conn, cid, t, day_ord, faith=rid)
    if ans != "accepted":
        return ""                                      # one soul a month: he asked, and was refused
    got = _rm().convert_soul(conn, t, rid, day=datetime.date.fromordinal(day_ord), asker=cid, via="preach")
    return t if got.get("ok") else ""


def first_askable(conn, cid, month, day_ord, keep):
    """The first soul of the preacher's circle, in his keyed order, who stands outside the player's keep and whom
    he may ask (preach_ok), or ''. Reads only. (afk-1129 WP-SLIDES: the per-soul location_of + ask_check was the
    opening strike's biggest run of reads. Every soul's place and faith now come in two queries; a soul whose ONE
    open faith is already the preacher's is skipped without ask_check - it can only refuse him ("they already
    keep your faith", or an earlier refusal) - and every other soul is put to preach_ok exactly as before, in the
    same order, so the soul chosen is the same. No die is thrown here: the order is the keyed h01.)"""
    h01 = religion.h01
    circle = sorted(circle_of(conn, cid), key=lambda x: (h01(f"preach|tgt|{cid}|{month}|{x}"), x))
    if not circle:
        return ""
    where = {}
    if keep:
        for c, loc in _rows(conn, "MATCH (c:Character)-[:LOCATED_IN]->(l:LocationNode) WHERE c.id IN $ids "
                                  "RETURN c.id, l.id ORDER BY c.id, l.id", {"ids": circle}):
            where.setdefault(c, loc)                   # location_of's ORDER BY l.id LIMIT 1
    mine = religion.religion_of(conn, cid)[0]
    mine = catalog.resolve_id(mine) if mine else ""
    faiths = {}
    if mine:
        for c, r in _rows(conn, "MATCH (c:Character)-[:FOLLOWS_RELIGION]->(r:ReligionNode) WHERE c.id IN $ids "
                                "RETURN c.id, r.id", {"ids": circle}):
            faiths.setdefault(c, []).append(r)
    for t in circle:
        if keep and where.get(t, "") in keep:
            continue
        theirs = faiths.get(t) or []
        if len(theirs) == 1 and catalog.resolve_id(theirs[0]) == mine:
            continue                                   # ask_check could only refuse (see above)
        if not preach_ok(conn, cid, t, day_ord):
            continue
        return t
    return ""


def preach_month(conn, d_ord, month):
    """The off-screen monthly pass: every preacher rolls his keyed die (PREACH_P_MONTH x fervor / 50). One query
    for the world; the dice and the circle only for those who are called. -> [(preacher, converted)]."""
    h01 = religion.h01
    words = _clergy_words()
    here_memo, seen, out = {}, set(), []
    keep = player_keep(conn)
    for cid, rid, secret, roles, vis, hid, loc, dob in _rows(
            conn, "MATCH (c:Character)-[:FOLLOWS_RELIGION]->(r:ReligionNode), (c)-[:LOCATED_IN]->(l:LocationNode) "
                  "WHERE coalesce(c.is_dead, false) = false AND NOT 'Player' IN c.roles "
                  "OPTIONAL MATCH (c)-[:SECRETLY_FOLLOWS]->(s:ReligionNode) "
                  "RETURN c.id, r.id, s.id, c.roles, c.visible_traits, c.hidden_traits, l.id, c.dob "
                  "ORDER BY c.id"):
        if cid in seen or secret:
            continue
        seen.add(cid)
        traits = set(vis or []) | set(hid or [])
        if "Zealous" not in traits and not any(str(r).strip().lower() in words for r in (roles or [])):
            continue
        rid = _rid(rid)
        if stance_of(rid) != "proselytizing":
            continue                                   # the cheap gate before the county lookup
        if loc not in here_memo:
            here_memo[loc] = religion.county_faith(conn, loc) if loc else ""
        if not _preacher_ok(rid, secret, roles, traits, here_memo[loc]) or not _adult(dob, d_ord):
            continue
        if h01(f"preach|{cid}|{month}") >= PREACH_P_MONTH * fervor_weight(conn, rid):
            continue
        if loc in keep:
            continue                                   # inside the player's keep he preaches on screen only
        out.append((cid, preach_off_screen(conn, cid, rid, d_ord, month, keep)))
    return out


# ---- the keep (idle lane) ----------------------------------------------------------------------------------

def preach_offers(conn, cid, ctx, now_min):
    """At most PREACH_OFFERS_MAX offers `[{'listener_cid', 'listener_name', 'faith', 'faith_name'}]` for the idle
    intent `proselytise`: a preacher (see `preacher_faith`), on a day the fervor-weighted die calls him, may ask
    these souls he stands among (co_present / people, never the player, never a stranger) to take his faith.
    Never raises; [] for anyone else."""
    try:
        if not cid or not isinstance(ctx, dict):
            return []
        day = int(now_min) // 1440
        rid = preacher_faith(conn, cid)
        if not rid:
            return []
        if religion.h01(f"preachoffer|{cid}|{day}") >= min(1.0, PREACH_IDLE_P * fervor_weight(conn, rid)):
            return []
        pool, seen = [], set()
        for src in ("co_present", "people"):
            for p in (ctx.get(src) or ()):
                t = p.get("cid") if isinstance(p, dict) else None
                if not t or t in seen or p.get("stranger"):
                    continue
                seen.add(t)
                pool.append((t, p.get("name") or "someone"))
        # (the lord is among those he may ask: he walks up and asks, and the lord answers by chip)
        pool.sort(key=lambda x: (religion.h01(f"preachoffer|{cid}|{day}|{x[0]}"), x[0]))
        out = []
        for t, name in pool:
            if preach_ok(conn, cid, t, day, allow_player=True):
                out.append({"listener_cid": t, "listener_name": name, "faith": rid, "faith_name": _faith_name(rid)})
                if len(out) >= PREACH_OFFERS_MAX:
                    break
        return out
    except Exception as exc:
        print(f"[faith_spread] preach offers skipped for {cid}: {exc}")
        return []


def make_ask(conn, preacher, target, day):
    """The V3 ask, face to face (conversion.ask, via 'present'): the asked soul answers in its own turn (or by
    the rules). Used by the idle lane on arrival and by the span's beat. Never raises; -> the ask's result dict."""
    try:
        from db import conversion
        return conversion.ask(conn, preacher, target, "present", day=int(day))
    except Exception as exc:
        print(f"[faith_spread] ask {preacher} -> {target} skipped: {exc}")
        return {"ok": False, "reason": str(exc)}


# ---- the span ------------------------------------------------------------------------------------------------
# The span's pursuit `proselytise` needs span_tables entries that are OPUS'S to write. Everything in
# span_choice / span_pursuits reads them through here, so the whole thing is a no-op while they are absent.
#   span_tables.PURSUITS['proselytise']['success']['preach']   (truthy) - the beat's success makes the V3 ask
#   span_tables.NPC_PURSUITS                                    contains 'proselytise'
#   span_choice.MENU_TEXTS['proselytise']                       non-empty (PROMPT, Opus)
# The other fields of the entry (who, skill, vs, base, risky, attraction, failure) are read by the existing
# contest / resolve code exactly as for 'devotion'.

def span_ready():
    try:
        from db import span_choice, span_tables
        spec = span_tables.PURSUITS.get("proselytise")
        return bool(spec and "proselytise" in span_tables.NPC_PURSUITS
                    and (span_choice.MENU_TEXTS.get("proselytise") or "").strip())
    except Exception:
        return False


def span_targets(conn, cid, known_ids):
    """The people a household soul may aim `proselytise` at (known, in the household, asked-able), and the
    pursuit's weight (his faith's fervor over 50; the table's fallback pick scales its weight by it).
    -> (people ids in order, weight). ([], 0) when he is no preacher or the span entry is absent."""
    if conn is None or not span_ready():
        return [], 0.0
    rid = preacher_faith(conn, cid)
    if not rid:
        return [], 0.0
    day = _today(conn)
    ok = [t for t in known_ids if t != cid and preach_ok(conn, cid, t, day)]
    return ok[:6], fervor_weight(conn, rid)


# ===========================================================================================================
# O2 - conversion through marriage
# ===========================================================================================================

def on_wedding(conn, groom, bride, mover, anchor, today):
    """An ARRANGED wedding has seated `mover` in `anchor`'s house (matchmaking._arranged_mover). In a cross-faith
    match the mover may take the anchor's faith: the V3 rules answer (zeal - the Zealous never - piety, regard,
    the faiths' tolerance, the spouse's pull, a keyed jitter), through convert_soul. The player never converts
    here: he is a fixed party and never the mover, and he is refused outright if he ever were - his faith moves
    by his own chip. -> convert_soul's result dict, or None when nothing was asked."""
    try:
        if not mover or not anchor or mover == _player(conn):
            return None
        day_ord = today.toordinal() if hasattr(today, "toordinal") else int(today)
        from db import conversion
        why, det = conversion.ask_check(conn, anchor, mover, day_ord)
        if why:
            return None                    # same faith, a child, a faith kept in secret, a pending ask...
        ans, _w = conversion.rules_answer(conn, anchor, mover, day_ord, faith=det["faith"])
        if ans != "accepted":
            return None
        got = _rm().convert_soul(conn, mover, det["faith"], day=datetime.date.fromordinal(day_ord),
                                 asker=anchor, via="marriage")
        return got if got.get("ok") else None
    except Exception as exc:
        print(f"[faith_spread] wedding conversion of {mover} skipped: {exc}")
        return None


# ===========================================================================================================
# the monthly door (finance_sweep._people_month)
# ===========================================================================================================

def month_step(conn, econ_st, fin_state, d):
    """Once a month (idempotent on the month number kept in fin_state['fs']['m']): NPC seizures, then the
    preachers' off-screen conversions. `econ_st` / `fin_state` are the pass's own dicts (the pass saves them).
    -> {"seized": [...], "preached": [(preacher, converted)]}."""
    d_ord = d.toordinal() if hasattr(d, "toordinal") else int(d)
    month = d_ord // 30
    box = fin_state.setdefault(_FK, {}) if isinstance(fin_state, dict) else {}
    if int(box.get("m") or -1) >= month:
        return {"seized": [], "preached": []}
    box["m"] = month
    out = {"seized": [], "preached": []}
    try:
        out["seized"] = npc_seize_month(conn, d_ord, month, econ_st, fin_state)
    except Exception as exc:
        print(f"[faith_spread] NPC seizure month skipped: {exc}")
    try:
        out["preached"] = preach_month(conn, d_ord, month)
    except Exception as exc:
        print(f"[faith_spread] preach month skipped: {exc}")
    return out
