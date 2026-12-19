"""
protection.py - the weak seek a protector (world-titles epic, wave 3, R2).

An INDEPENDENT count or duke (no de facto liege, TitleNode.independent_since > 0) who is
under pressure may once a month swear fealty to a PROTECTOR: a bordering realm top of a
HIGHER tier. Pressure is any of

  * a DEFENDER in an open war;
  * RAIDED (a cb_border_raid war against him) within the last year;
  * OUT-NUMBERED by a bordering higher realm by war_catalog.DEMAND_FEALTY_RATIO or more;
  * FEARING a bordering higher realm's ruler (FEAR_OF, 0..100, the scale war_engine's muster
    reads as `fear / 4`): afraid of a neighbour before the neighbour has done anything.

The monthly chance rises with the raids suffered, the open wars, the strength ratio, the
fear and an empty chest, and falls with the ruler's pride (temperament has no "pride" axis: ambition, boldness and honour
less rationality stand for it).

The protector: prefer the realm of his de jure liege, then his own faith, then the
strongest, ties by id. A realm whose ruler he FEARS or who raided him is picked only when
no one else qualifies (he kneels to a shield against that man, not to the man), and then at
a lower chance (kneeling to the bully is submission).

Choices (named in the report):
  * The PLAYER never swears (his tops are skipped). When a pressured neighbour picks the player
    as protector, a `protection_offer` diplomatic instrument is sent instead of silent `swear()`.
  * A man who LEADS an attack, or is an ally in any open war, does not swear. A man who is
    only a DEFENDER may: his defensive wars end in a WHITE peace (war_engine._make_peace with
    an empty basket: truce, hosts home, no terms) - he has put himself under a protector, the
    attacker's cause against an independent no longer stands. A defender whose attacker is the
    player or the chosen protector does not swear (the player's war is never pulled out from
    under him; a man does not kneel to the man he is fighting).
  * Record: life_deeds.oath_of_fealty (the deed war_engine's demand-fealty peace mints): the
    two courts and their kin know; no notice, no toast. Run AFTER the account's commit
    (ruler_ai.after_commit), never inside a transaction.

Deterministic: every roll is h01-keyed on (title, month); every query is ordered; sets are
differenced in Python (Kuzu law).
"""
import datetime
import zlib

from db import death_engine as de

RAID_WINDOW_DAYS = 365
FEAR_MIN = 30                  # a fear of this much (0..100) is a reason to seek a shield
BASE_P = 0.0
P_PER_RAID = 0.03              # x raids suffered in the year (at most RAID_COUNT_MAX)
RAID_COUNT_MAX = 4
P_DEFENDER = 0.06
P_OUTNUMBERED = 0.004           # at the ratio; + up to P_OUTNUMBERED_MORE as it grows to 8
P_OUTNUMBERED_MORE = 0.006
P_FEAR = 0.05                  # x fear/100
P_EMPTY_CHEST = 0.01
EMPTY_CHEST_FRAC = 0.25        # a chest under this share of war_engine.war_chest_need
SUBMISSION_MULT = 0.5          # kneeling to the man he fears or who raided him
P_MAX = 0.6
PRIDE_DIV = 150.0              # pride -100..100 -> chance x (1 - pride/150), 0.3..1.5
OFFER_KIND, REFUSAL_COOLDOWN_DAYS = "protection_offer", 180
BORDER_FRICTION_OPINION, DE_JURE_FRICTION_OPINION, PROTECTED_OPINION, REFUSE_OPINION = -15, -10, 10, -5


def h01(key):
    return (zlib.crc32(str(key).encode()) % 100000) / 100000.0


def _rows(conn, q, p=None):
    res = conn.execute(q, p or {})
    out = []
    while res.has_next():
        out.append(res.get_next())
    return out


def _clamp(x, lo, hi):
    return max(lo, min(hi, x))


def _borders(ctx):
    """{realm_top: {neighbouring realm_top}} from one BORDERS read over the county seats."""
    loc_title = {loc: t for t, loc in ctx._county_loc.items()}
    if not loc_title:
        return {}
    out = {}
    for x, y in _rows(ctx.conn,
                      "MATCH (x:LocationNode)-[:BORDERS]-(y:LocationNode) "
                      "WHERE x.id IN $ids AND y.id IN $ids RETURN x.id, y.id "
                      "ORDER BY x.id, y.id", {"ids": sorted(loc_title)}):
        a = ctx.realm_top(loc_title[x])
        b = ctx.realm_top(loc_title[y])
        if a != b:
            out.setdefault(a, set()).add(b)
    return out


def _tier(ctx, tid):
    return de.TIER_ORDER.get(ctx._title.get(tid, ("",))[0], 0)


def _independents(conn):
    return [r[0] for r in _rows(
        conn, "MATCH (t:TitleNode) WHERE coalesce(t.independent_since, 0) > 0 "
              "RETURN t.id ORDER BY t.id")]


def _dj_chain_tops(ctx, tid):
    """The realm tops of the titles above `tid` by de jure right, nearest first."""
    out, cur, seen = [], tid, set()
    while cur in ctx._dj_liege and cur not in seen and len(seen) < 6:
        seen.add(cur)
        cur = ctx._dj_liege[cur]
        top = ctx.realm_top(cur)
        if top not in out:
            out.append(top)
    return out


def _pride(vals):
    """Resistance to kneeling, -100..100: ambition, boldness and honour, less the cool head's
    rationality (as war_engine._yield_temper reads boldness+honour)."""
    g = lambda k: float(vals.get(k, 0))
    return (g("ambition") + g("boldness") + g("honour")) / 3.0 - g("rationality") / 3.0


def assess(conn, ctx, wars, tid, borders, player_cids, vals, day_ord, player_tids=()):
    """-> None (not a candidate / no pressure) or a dict
    {tid, ruler, p, triggers, protectors: [ordered top ids], feared: {top: fear}, raiders: set,
     defender_wars: [war]}. Pure reads."""
    ruler = ctx.ruler_of(tid)
    if not ruler or ruler in player_cids:
        return None
    if tid in ctx._liege:
        return None                                    # a stale stamp: he has a liege
    mine = set(ctx.members(tid))
    for t in ctx._char_titles.get(ruler, ()):
        if t not in mine:
            return None                                # a man of two realms: not a lone independent
    my_tier = _tier(ctx, tid)
    if my_tier not in (1, 2):
        return None
    defend, attacked_by, in_field = [], set(), False
    from db import war_engine
    for w in wars:
        sides_a = set(war_engine.side_tops(w, "attacker"))
        sides_d = set(war_engine.side_tops(w, "defender"))
        if w["attacker_title"] == tid:
            in_field = True                            # he leads an attack: no oath
        elif w["defender_title"] == tid:
            defend.append(w)
            attacked_by.add(w["attacker_title"])
        elif tid in sides_a or tid in sides_d:
            in_field = True                            # an ally somewhere: no oath
    if in_field:
        return None
    for w in defend:
        a_ruler = ctx.ruler_of(w["attacker_title"])
        if a_ruler in player_cids:
            return None                                # never pull a war from under the player
        # Final review F5: nor when the player's banners ride on the attacking side (an ally's
        # side top, or a vassal title inside the attacking realm)
        side_a = set(war_engine.side_tops(w, "attacker")) | set(ctx.members(w["attacker_title"]))
        if set(player_tids or ()) & side_a:
            return None
    raiders = set(attacked_by)
    raids = 0
    for wid, atk, dfd, started in _rows(
            conn, "MATCH (w:WarNode) WHERE w.cb = 'cb_border_raid' AND w.defender_title = $t "
                  "RETURN w.id, w.attacker_title, w.defender_title, w.started_day "
                  "ORDER BY w.id", {"t": tid}):
        if int(started or 0) >= day_ord - RAID_WINDOW_DAYS:
            raids += 1
            raiders.add(atk)
    nbrs = sorted(n for n in borders.get(ctx.realm_top(tid), ()) | borders.get(tid, set())
                  if n != tid and _tier(ctx, n) > my_tier and ctx.ruler_of(n))
    from db import war_catalog
    my_str = max(1, ctx.strength(tid))
    ratio = 0.0
    feared = {}
    for n in nbrs:
        ratio = max(ratio, ctx.strength(n) / my_str)
        f = ctx.fear(ruler, ctx.ruler_of(n))
        if f > 0:
            feared[n] = f
    # repute seeds a fear of every stronger neighbour, the liked same-faith King included: only
    # fear of a neighbour he DISLIKES makes that neighbour "the bully" or drives him to a shield
    bully_fear = {n: f for n, f in feared.items() if ctx.opinion(ruler, ctx.ruler_of(n)) < 0}
    outnumbered = ratio >= war_catalog.DEMAND_FEALTY_RATIO
    fear_max = max([f for f in bully_fear.values()] or [0])
    triggers = []
    if defend:
        triggers.append("defender")
    if raids:
        triggers.append("raided")
    if outnumbered:
        triggers.append("outnumbered")
    if fear_max >= FEAR_MIN:
        triggers.append("fear")
    if not triggers:
        return None
    p = BASE_P
    p += P_PER_RAID * min(raids, RAID_COUNT_MAX)
    if defend:
        p += P_DEFENDER
    if outnumbered:
        p += P_OUTNUMBERED + P_OUTNUMBERED_MORE * _clamp(
            (ratio - war_catalog.DEMAND_FEALTY_RATIO) / (8.0 - war_catalog.DEMAND_FEALTY_RATIO), 0.0, 1.0)
    if fear_max >= FEAR_MIN:
        p += P_FEAR * fear_max / 100.0
    chest_need = war_engine.war_chest_need(my_str)
    if ctx.gold(tid) < chest_need * EMPTY_CHEST_FRAC:
        p += P_EMPTY_CHEST
        triggers.append("empty_chest")
    p *= _clamp(1.0 - _pride(vals) / PRIDE_DIV, 0.3, 1.5)
    # candidate protectors: bordering higher realms, none at war with him
    # F5: a protector who is an ally of EITHER side of a war he is in is no shield
    foes = {w["attacker_title"] for w in wars if w["defender_title"] == tid} | \
           {w["defender_title"] for w in wars if w["attacker_title"] == tid}
    for w in wars:
        if w["defender_title"] == tid or w["attacker_title"] == tid:
            foes |= set(war_engine.side_tops(w, "attacker")) | set(war_engine.side_tops(w, "defender"))
    foes.discard(tid)
    djc = _dj_chain_tops(ctx, tid)
    my_faith = ctx.faith_of(tid)

    def key(n):
        bad = n in raiders or bully_fear.get(n, 0) >= FEAR_MIN
        return (bad, 0 if n in djc else 1,
                0 if (my_faith and ctx.faith_of(n) == my_faith) else 1,
                -ctx.strength(n), n)
    prot = sorted((n for n in nbrs if n not in foes), key=key)
    if not prot:
        return None
    return {"tid": tid, "ruler": ruler, "p": min(P_MAX, p), "triggers": triggers,
            "protectors": prot, "feared": feared, "raiders": raiders,
            "defender_wars": defend, "ratio": ratio, "key": key}


def _liege_for(ctx, tid, protector):
    """Where the edge points: the protector's top, or - A10's chain - the Duke of the candidate's
    de jure line who sits inside the protector's realm under a DIFFERENT man (county ->
    duchy -> kingdom), as war_engine._apply_term wires a won vassal."""
    if _tier(ctx, tid) == 1:
        up = ctx._dj_liege.get(tid)
        if (up and up != protector and _tier(ctx, up) == 2 and ctx.realm_top(up) == protector
                and ctx.ruler_of(up) and ctx.ruler_of(up) != ctx.ruler_of(tid)
                and ctx.ruler_of(up) != ctx.ruler_of(protector)):
            return up
    return protector


def swear(conn, ctx, a, protector, day_ord):
    """Carry out one oath. -> event dict, or None if a defensive war would not end."""
    from db import titles, war_engine
    tid = a["tid"]
    for w in a["defender_wars"]:
        try:
            war_engine._make_peace(conn, w, "white", day_ord, [], terms=[])
        except Exception as exc:
            print(f"[protection] war {w.get('id')} not ended for {tid}: {exc}")
        row = _rows(conn, "MATCH (w:WarNode {id: $i}) RETURN w.status", {"i": w["id"]})
        if row and row[0][0] != "ended":
            return None
    liege_to = _liege_for(ctx, tid, protector)
    conn.execute("BEGIN TRANSACTION")
    try:
        conn.execute("MATCH (t:TitleNode {id: $t})-[r:DE_FACTO_VASSAL_OF]->(:TitleNode) DELETE r",
                     {"t": tid})
        conn.execute("MATCH (t:TitleNode {id: $t}), (l:TitleNode {id: $l}) "
                     "CREATE (t)-[:DE_FACTO_VASSAL_OF]->(l)", {"t": tid, "l": liege_to})
        titles.clear_independent(conn, tid)
        conn.execute("COMMIT")
    except Exception as exc:
        try:
            conn.execute("ROLLBACK")
        except Exception:
            pass
        print(f"[protection] oath of {tid} rolled back: {exc}")
        return None
    vassal, lord = a["ruler"], ctx.ruler_of(liege_to)
    try:
        from db import ruler_circle
        # F5: the protector's own ruler too (the oath's lord may be the duke of his line)
        ruler_circle.meet(conn, cids=sorted({c for c in (vassal, lord, ctx.ruler_of(protector)) if c}))
    except Exception as exc:
        print(f"[protection] ruler meetings skipped: {exc}")
    try:
        from db import life_deeds
        life_deeds.oath_of_fealty(conn, vassal, lord, day_ord * 1440 + 10 * 60)
    except Exception as exc:
        print(f"[protection] fealty deed skipped: {exc}")
    try:
        from db import station_meetings
        station_meetings.run(conn)
    except Exception as exc:
        print(f"[protection] met-by-station skipped: {exc}")
    return {"title": tid, "vassal": vassal, "protector": protector, "liege_title": liege_to,
            "lord": lord, "triggers": list(a["triggers"]), "p": a["p"]}


def run(conn, day_ord=None):
    """The monthly pass (called from ruler_ai.after_commit, outside any transaction).
    -> [oath event dict]."""
    from db import war_engine, temperament
    if day_ord is None:
        row = _rows(conn, "MATCH (g:GameState) RETURN g.current_date")
        day_ord = row[0][0].toordinal() if row and row[0][0] else 0
    cands = _independents(conn)
    if not cands:
        return []
    ctx = war_engine.WarContext(conn, day_ord)
    _pid, player_tids = war_engine._player_and_titles(conn)
    player_cids = set()
    if _pid:
        player_cids.add(_pid)
    wars = war_engine.active_wars(conn)
    borders = _borders(ctx)
    d = datetime.date.fromordinal(day_ord)
    mkey = d.year * 12 + d.month
    rulers = sorted({ctx.ruler_of(t) for t in cands if ctx.ruler_of(t)})
    vals_all = temperament.values_for(conn, rulers) if rulers else {}
    out = []
    for tid in cands:                                  # ORDER BY id: first come, first sworn
        if tid in ctx._liege:
            continue
        a = assess(conn, ctx, wars, tid, borders, player_cids,
                   vals_all.get(ctx.ruler_of(tid)) or {}, day_ord, player_tids)
        if not a:
            continue
        if h01(f"protector|{tid}|{mkey}") >= a["p"]:
            continue
        key = a["key"]
        for prot in a["protectors"]:
            if ctx.ruler_of(prot) in player_cids:
                if _has_open_offer(conn, tid, prot): break
                if _refusal_until(conn, tid, prot) > day_ord: continue
                if key(prot)[0] and h01(f"protector_submit|{tid}|{mkey}") >= SUBMISSION_MULT: break
                send_protection_offer(conn, ctx, a, prot, day_ord); break
            sub = key(prot)[0]
            if sub and h01(f"protector_submit|{tid}|{mkey}") >= SUBMISSION_MULT:
                break                              # the only shield is the bully: not this month
            ev = swear(conn, ctx, a, prot, day_ord)
            if ev:
                out.append(ev)
                ctx, wars = war_engine.WarContext(conn, day_ord), war_engine.active_wars(conn)
                borders = _borders(ctx)
            break
    return out


# ------------------------------------------------ player protection offers (OI-2180)

def _refusal_until(conn, tid, prot):
    try: from db import finance_engine as fe; return int(((fe._load_state(conn).get("protection_refused") or {}).get(f"{tid}|{prot}")) or 0)
    except Exception: return 0

def _record_refusal(conn, tid, prot, day_ord):
    from db import finance_engine as fe
    st = fe._load_state(conn)
    st["protection_refused"] = {**{k: int(v) for k, v in (st.get("protection_refused") or {}).items() if int(v or 0) > int(day_ord)},
                                f"{tid}|{prot}": int(day_ord) + REFUSAL_COOLDOWN_DAYS}
    fe._save_state(conn, st)

def _has_open_offer(conn, tid, prot):
    try:
        from db import diplomacy as dp
        return any(i.get("kind") == OFFER_KIND and i.get("state") in ("riding", "arrived") and i.get("from_title") == tid and i.get("to_title") == prot
                   for i in (dp.load_state(conn).get("instruments") or {}).values())
    except Exception: return False

def is_offer_stale(conn, inst):
    """True when the offered title is no longer an independent holding of its sender or protector changed."""
    p, vcid, pcid = inst.get("payload") or {}, str(inst.get("from_cid") or ""), str(inst.get("to_cid") or "")
    tid, prot = str(p.get("vassal_tid") or inst.get("from_title") or ""), str(p.get("protector_top") or inst.get("to_title") or "")
    from db import lieges
    if not (tid and prot and vcid and pcid) or lieges.holder_of(conn, tid) != vcid or lieges.holder_of(conn, prot) != pcid: return True
    return bool(_rows(conn, "MATCH (:TitleNode {id: $t})-[:DE_FACTO_VASSAL_OF]->(l:TitleNode) RETURN l.id ORDER BY l.id LIMIT 1", {"t": tid}))

def send_protection_offer(conn, ctx, a, prot, day_ord, *, immediate=False):
    """Queue a `protection_offer` diplomatic letter to the player instead of silent swear()."""
    from db import diplomacy as dp
    tid, vcid, pcid = a["tid"], a["ruler"], ctx.ruler_of(prot)
    if not (tid and vcid and pcid and prot): return None
    trow = _rows(conn, "MATCH (t:TitleNode {id: $t}) RETURN coalesce(t.name, t.id)", {"t": tid})
    pl = {"vassal_tid": tid, "vassal_cid": vcid, "vassal_title_name": str(trow[0][0]) if trow else tid,
          "protector_top": prot, "triggers": list(a.get("triggers") or []), "raiders": sorted(a.get("raiders") or ()),
          "defender_war_ids": [w["id"] for w in (a.get("defender_wars") or []) if w.get("id")], "p": float(a.get("p") or 0.0)}
    inst = dp.send(conn, OFFER_KIND, vcid, pcid, pl, int(day_ord), from_title=tid, to_title=prot, immediate=immediate)
    dp.after_commit(conn, inst.get("letters") or []); return inst

def _narrate_protection_offer(conn, inst):
    from db import diplomacy as dp
    p, who = inst.get("payload") or {}, dp.label_of(conn, dp.player_id(conn), inst.get("from_cid"))
    tname = str(p.get("vassal_title_name") or dp._title_name(conn, inst.get("from_title")) or "their holding")
    tr = ", ".join(str(x).replace("_", " ") for x in (p.get("triggers") or ()) if x)
    return f"{who} of {tname} begs to swear fealty under your banner for protection" + (f" ({tr})." if tr else ".")

def _arrive_protection_offer(conn, inst, _day):
    if is_offer_stale(conn, inst): inst["state"], inst["void_why"] = "void", "moot"
    return []

def _on_answer_protection_offer(conn, inst, choice, day):
    from db import diplomacy as dp, feudal_dues as fd, war_engine as we
    p, day, vcid, pcid = inst.get("payload") or {}, int(day), str(inst.get("from_cid") or ""), str(inst.get("to_cid") or "")
    tid, prot = str(p.get("vassal_tid") or inst.get("from_title") or ""), str(p.get("protector_top") or inst.get("to_title") or "")
    who, tname = dp.label_of(conn, pcid, vcid), str(p.get("vassal_title_name") or dp._title_name(conn, tid) or tid)
    if choice == "refuse":
        _record_refusal(conn, tid, prot, day); fd._bump_opinion(conn, vcid, pcid, REFUSE_OPINION)
        line = f"You refuse {who}'s plea for protection; {tname} stands alone."
        return [{"line": line}, {"sender": pcid, "recipient": vcid, "body": line, "intent": "news", "deliver": "out"}]
    ctx, wars = we.WarContext(conn, day), we.active_wars(conn)
    if tid in ctx._liege or ctx.ruler_of(tid) != vcid or ctx.ruler_of(prot) != pcid or _tier(ctx, prot) <= _tier(ctx, tid):
        return [{"line": f"{tname} is no longer free to swear fealty under your banner."}]
    def_wars = [w for w in wars if w.get("defender_title") == tid]
    if any(prot in (set(we.side_tops(w, "attacker")) | set(ctx.members(w["attacker_title"]))) for w in def_wars):
        return [{"refused": True, "line": f"You stand at war against {tname}; they cannot kneel under your banner now."}]
    ev = swear(conn, ctx, {"tid": tid, "ruler": vcid, "defender_wars": def_wars, "triggers": list(p.get("triggers") or []), "p": float(p.get("p") or 0.0)}, prot, day)
    if not ev: return [{"refused": True, "line": "The oath could not be sworn while their war stands unsettled."}]
    rivals = set(p.get("raiders") or ()) | {w["attacker_title"] for w in def_wars if w.get("attacker_title")}
    for rt in sorted(rivals):
        if (rc := ctx.ruler_of(rt)) and rc not in (pcid, vcid): fd._bump_opinion(conn, rc, pcid, BORDER_FRICTION_OPINION)
    for dj in _dj_chain_tops(ctx, tid):
        if dj != prot and dj not in rivals and (dc := ctx.ruler_of(dj)) and dc not in (pcid, vcid): fd._bump_opinion(conn, dc, pcid, DE_JURE_FRICTION_OPINION)
    fd._bump_opinion(conn, vcid, pcid, PROTECTED_OPINION)
    line = f"{who} kneels and swears fealty for {tname} under your banner."
    return [{"line": line}, {"sender": pcid, "recipient": vcid, "body": line, "intent": "news", "deliver": "out"}]

def register_kinds():
    from db import diplomacy as dp
    dp.register_kind(OFFER_KIND, arrive=_arrive_protection_offer,
                     answers=lambda _i: [{"id": "accept", "label": "Accept vassal"}, {"id": "refuse", "label": "Refuse"}],
                     on_answer=_on_answer_protection_offer, narrate=_narrate_protection_offer)
register_kinds()
