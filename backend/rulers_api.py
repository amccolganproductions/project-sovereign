"""
rulers_api.py - the Rulers window's data (Realm Statecraft wave 2, plan 2.1/2.3).

GET /api/rulers/index   the realm tree as the lord may see it: every title once
                        with its de facto liege, de jure parent, holder, the
                        lord's knowledge tier WORD, at-war flag, state religion
                        and whether he holds / serves it. No figures.
GET /api/rulers/{id}    one ruler's sheet. {id} is a TitleNode id OR a County /
                        Duchy / Kingdom LocationNode id (a map click).

THE LAW. Every figure goes through realm_knowledge; this module writes no gate.
The tier of a title is Survey.tier(tid); what leaves the door at each tier:

  UNKNOWN  the name, rank, holder, the public hierarchy (liege chain, vassals,
           de jure parent), wars (heraldry), the SHAPE of the house, the state
           religion at every level of the tree.
  KNOWN    + army band, wealth band, exports, alliances (derived, wave 3),
           the folk's faith as a sentence, the ruler's skills (self-gated by
           skills.dossier_skills), and his temperament in words once the
           PERSON is known (the dossier's own rule: the "trait" fact).
  REAL     + levy pool, companies, knights, treasury, renders, works
           as numbers and the faith shares (unrest as a BAND KEY, never a number;
           scarcity v2.11) - for his own realm and his de facto
           vassals, read LIVE. A REAL that rests on a spy's REPORT shows the
           report's dated snapshot and its date ("a report of <date>"), never
           live numbers. Hosts are BANDS even at REAL (the war_api.py header
           law); no war score crosses this boundary, ever.

SCARCITY v2.8 - the councillors carry the economy. The chancellor's EMBASSY brings
home the official trade picture of a realm in words (`trade`: gluts, lacks,
what its towns crave, how its barns stand - a report of a date that goes stale
as one does, gone when the embassy's KNOWN lapses). The spymaster's REPORT adds
the hidden picture in numbers (`figures.stores_months`, `prices`, `debt`, frozen
at the report's date) and his SECRETS from that court (`secrets`: ids and kinds;
the secret itself is a Deed the lord now knows, shown on its holder's dossier).

Reads only - except POST /api/faith_policy (conversion V1: the player's own counties'
faith policy, db/faith_policy.py). Nothing else here writes the graph or the knowledge store.
"""
import datetime

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel

from db import realm_knowledge as rk
from db import death_engine as de

router = APIRouter()
_conn = None   # fallback only: the live handle is war_api's

RANK = {"Count": "County", "Duke": "Duchy", "King": "Kingdom",
        "Emperor": "Empire"}
_LOC_WANTS = {"County": "Count", "Duchy": "Duke", "Kingdom": "King",
              "Empire": "Emperor"}
MAX_EXPORT_COUNTIES = 40


def configure(conn):
    global _conn
    _conn = conn


def _live():
    import war_api
    return war_api._conn or _conn


_rows = rk._rows
_one = rk._one


# ------------------------------------------------------------------- helpers

def _clean(name):
    """Worldgen doubles the style ("Kingdom of Kingdom of X")."""
    for pre in ("Kingdom of ", "Duchy of ", "County of "):
        if name and name.startswith(pre + pre):
            return name[len(pre):]
    return name or ""


def _plain(name):
    """The place alone: "Duchy of Aelmarch" -> "Aelmarch"."""
    n = _clean(name)
    for pre in ("Kingdom of ", "Duchy of ", "County of ", "Empire of ",
                "the Empire of "):
        if n.startswith(pre):
            return n[len(pre):]
    return n


def _tier_word(t):
    return rk.TIER_WORDS.get(t, "unknown")


def _portrait_url(cid):
    return f"/api/character/{cid}/portrait" if cid else None


def _title_table(conn):
    """{tid: (name, tier)} - names and tiers only, never a figure."""
    return {r[0]: (_clean(r[1]), r[2]) for r in _rows(
        conn, "MATCH (t:TitleNode) RETURN t.id, t.name, t.tier")}


def _people(conn, cids):
    """{cid: (name, dob, gender, placeholder)} in one query."""
    ids = [c for c in dict.fromkeys(cids) if c]
    if not ids:
        return {}
    return {r[0]: (r[1] or "", r[2], r[3], bool(r[4])) for r in _rows(
        conn, "MATCH (c:Character) WHERE c.id IN $ids RETURN c.id, c.name, "
              "c.dob, c.gender, coalesce(c.is_placeholder, false)",
        {"ids": ids})}


def _state_religions(conn):
    """{tid: (religion id, name)} for every title - one query."""
    return {r[0]: (r[1], r[2]) for r in _rows(
        conn, "MATCH (t:TitleNode)-[:STATE_RELIGION]->(r:ReligionNode) "
              "RETURN t.id, r.id, r.name ORDER BY t.id, r.id")}


def _known_war_deeds(conn, pid, wars):
    """Set of declared_war deed ids that `pid` knows with a non-empty via."""
    from db import war_deeds
    if not pid or not wars:
        return set()
    dids = [war_deeds.deed_id_of(w["id"]) for w in wars if w.get("id")]
    if not dids:
        return set()
    return {r[0] for r in _rows(
        conn,
        "MATCH (:Character {id: $c})-[r:KNOWS_DEED]->(d:Deed) "
        "WHERE d.id IN $ids RETURN d.id, r.via",
        {"c": pid, "ids": dids}) if r[1]}


def _knows_war(conn, pid, war_row, tier_of, known_deeds=None, my_titles=None):
    """Does `pid` know of `war_row`? True when it is his own war (one of his
    titles is attacker or defender, or he is the claimant), OR he was told of
    the declaration (`deeds.via_of` on `war_deeds.deed_id_of(war_id)`), OR the
    realm's `realm_knowledge` tier for a title in the war is >= `rk.KNOWN`."""
    from db import deeds, war_deeds, war_engine
    if not pid or not war_row:
        return False
    if war_row.get("claimant_cid") == pid:
        return True
    war_titles = [t for t in (
        war_row.get("attacker_title"),
        war_row.get("defender_title"),
        *war_engine.war_allies(war_row, "attacker"),
        *war_engine.war_allies(war_row, "defender"),
    ) if t]
    if my_titles is None:
        sv_obj = getattr(tier_of, "__self__", None) if callable(tier_of) else (
            tier_of if hasattr(tier_of, "held") else None)
        if sv_obj is not None and hasattr(sv_obj, "held"):
            my_titles = set(sv_obj.held.get(pid) or ())
        else:
            my_titles = {r[0] for r in _rows(
                conn, "MATCH (:Character {id: $p})-[:HOLDS_TITLE]->(t:TitleNode) "
                      "RETURN t.id", {"p": pid})}
    if any(t in my_titles for t in war_titles):
        return True
    wid = war_row.get("id")
    if wid:
        did = war_deeds.deed_id_of(wid)
        if known_deeds is not None:
            if did in known_deeds:
                return True
        elif deeds.via_of(conn, pid, did):
            return True
    for t in war_titles:
        if callable(tier_of):
            t_tier = tier_of(t)
        elif hasattr(tier_of, "tier") and callable(tier_of.tier):
            t_tier = tier_of.tier(t)
        elif isinstance(tier_of, dict):
            t_tier = tier_of.get(t, rk.UNKNOWN)
        else:
            t_tier = rk.UNKNOWN
        if t_tier >= rk.KNOWN:
            return True
    return False


def _war_tops(conn, pid=None, sv=None, mine=None):
    from db import war_engine
    wars = war_engine.active_wars(conn)
    if pid and sv is not None:
        known_deeds = _known_war_deeds(conn, pid, wars)
        my_set = set(mine) if mine is not None else set(sv.held.get(pid) or ())
        wars = [w for w in wars if _knows_war(
            conn, pid, w, sv.tier, known_deeds=known_deeds, my_titles=my_set)]
    return wars, war_engine._tops_at_war(wars)


def _intent_block(conn, pid, tid, sv, table):
    """The lord's standing word of this realm's war preparation (realm_knowledge
    intent, written only on delivery by db/carriers.py), at the level known -
    'rumour' (arming), 'signs' (and what shows, the aim unknown), 'sure' (aim,
    cause, stage) - with its source, carrier, the day it was SEEN and the day
    it REACHED him. None when he has none. Facts only: the window words it."""
    top = sv.realm_top(tid)
    attacker, ent = tid, rk.intent_of(conn, pid, tid, sv.day)
    if not ent and top != tid:
        attacker, ent = top, rk.intent_of(conn, pid, top, sv.day)
    if not ent:
        return None
    tt = ent.get("target_top") or ""
    cname = ""
    if ent.get("carrier_cid"):
        try:                        # a name only as the lord knows it, never the raw node name
            from db import diplomacy as _dp
            cname = _dp.label_of(conn, pid, ent["carrier_cid"]) or ""
        except Exception:
            cname = ""
    return {"level": ent["level"], "attacker_top": attacker,
            "target_top": tt or None,
            "target_name": (_plain(table.get(tt, (tt, ""))[0]) if tt else None),
            "stage": ent.get("stage") or None,
            "cause": ent.get("cause") or None,
            "signs": list(ent.get("signs") or []),
            "source": ent.get("source") or "",
            "carrier": {"id": ent.get("carrier_cid") or "", "name": cname},
            "seen_day": ent.get("seen_day"), "reached_day": ent.get("reached_day"),
            "seen_date": _date_words(ent.get("seen_day")),
            "reached_date": _date_words(ent.get("reached_day")),
            "age_days": ent.get("age"), "fresh": bool(ent.get("fresh"))}


def _spies_at_court_block(conn, pid, tid, day):
    """The lord's own people placed at this court ("your people there") and the
    plots he knows of there. The spy staff (db/spy_staff.py, C6a) owns the
    first two; until it is present the block is empty. Guarded: a missing
    module is an empty block, never an error."""
    empty = {"agents": [], "informers": [], "known_plots": []}
    try:
        from db import spy_staff
    except ImportError:
        return empty
    view = spy_staff.at_court_view(conn, pid, tid, day)
    if not isinstance(view, dict):
        return empty
    return {"agents": list(view.get("agents") or []),
            "informers": list(view.get("informers") or []),
            "known_plots": list(view.get("known_plots") or [])}


def _date_words(day):
    from db import finance_model as fm
    try:
        d = datetime.date.fromordinal(int(day))
    except (TypeError, ValueError, OverflowError):
        return ""
    return f"{d.day} {fm.MONTH_NAMES[d.month - 1]} {d.year}"


def _age(dob, today_ord):
    if not dob or not today_ord:
        return None
    t = datetime.date.fromordinal(today_ord)
    return t.year - dob.year - ((t.month, t.day) < (dob.month, dob.day))


def _sort_key(tier_by_id, names):
    return lambda t: (-de.TIER_ORDER.get(tier_by_id.get(t, ""), 0),
                      names.get(t, ""), t)


# --------------------------------------------------------------------- index

def build_index(conn):
    pid = rk.player_id(conn)
    sv = rk.Survey(conn, pid) if pid else None
    table = _title_table(conn)
    out = {"titles": [], "roots": [], "me": {"id": pid, "titles": [],
                                             "liege": None}}
    if sv is None:
        return out
    from db import deeds
    holders = {t: sv.holder.get(t) for t in table}
    all_cids = [c for c in holders.values() if c]
    people = _people(conn, all_cids)
    namer = deeds.viewer_namer(conn, pid)
    namer.prefetch(all_cids)
    religion = _state_religions(conn)
    mine = sorted(sv.held.get(pid) or [])
    serves = set()
    for t in mine:
        serves.update(sv.chain_up(t))
    serves -= set(mine)   # a duke's own duchy is not "his liege" (he holds it too)
    _wars, tops = _war_tops(conn, pid, sv, mine)
    vassal_of_me = set()
    for t in mine:
        vassal_of_me |= sv.subtree(t) - {t}
    names = {t: v[0] for t, v in table.items()}
    tier_by_id = {t: v[1] for t, v in table.items()}
    order = _sort_key(tier_by_id, names)

    rows = []
    for tid in sorted(table, key=order):
        name, tier = table[tid]
        cid = holders.get(tid)
        pn = people.get(cid) if cid else None
        # a spy's or envoy's report on the realm names its ruler too
        known_holder = bool(
            cid and (cid == pid or tid in mine or tid in serves
                     or namer.knows(cid) or sv.tier(tid) >= rk.KNOWN)
        )
        if not cid:
            holder_obj = None
        elif known_holder:
            holder_obj = {"id": cid, "name": pn[0] if pn else "",
                          "portrait_url": _portrait_url(cid), "known": True}
        else:
            holder_obj = {"id": "", "name": "", "portrait_url": "",
                          "known": False}
        rid = religion.get(tid)
        relation = ("mine" if tid in mine else "liege" if tid in serves
                    else "vassal" if tid in vassal_of_me else "")
        rows.append({
            "id": tid, "name": _plain(name) or name, "label": name,
            "rank": RANK.get(tier, tier), "tier": tier,
            "holder": holder_obj,
            "vacant": cid is None,
            "knowledge": rk.TIER_WORDS[sv.tier(tid)],
            "why": sv.why(tid),
            "at_war": sv.realm_top(tid) in tops or tid in tops,
            "religion": ({"id": rid[0], "name": rid[1]} if rid else None),
            "held": tid in mine, "serves": tid in serves,
            "relation": relation,
            "liege": sv.liege.get(tid),
            "de_jure": sv.dj_liege.get(tid),
            "vassals": sorted(sv._kids.get(tid, ()), key=order),
            "capital": sv.cap.get(tid),
        })
    out["titles"] = rows
    out["roots"] = [r["id"] for r in rows if not r["liege"]]
    # the title above his TOP held title (a duke who also holds a county has
    # the duke's liege, never his own duchy)
    from db import lieges
    nearest = lieges.liege_title_of(conn, pid)
    out["me"] = {"id": pid, "titles": mine, "liege": nearest}
    return out


# -------------------------------------------------------------- resolve an id

def _cap_map(conn):
    """{location id: [title ids]} for EVERY tier (Survey.loc_title is
    Count-only)."""
    m = {}
    for lid, tid in _rows(
            conn, "MATCH (t:TitleNode)-[:CAPITAL_LOCATION]->(l:LocationNode) "
                  "RETURN l.id, t.id ORDER BY l.id, t.id"):
        m.setdefault(lid, []).append(tid)
    return m


def resolve(conn, sv, ident):
    """-> (tid, via) or (None, None). A TitleNode id is itself; a LocationNode
    id resolves to its de facto title: the title whose capital it is (a county
    -> its Count title, a duchy / kingdom node -> its Duke / King title), else
    the title of the nearest enclosing place that is one (CONTAINS)."""
    if ident in sv.tier_name:
        return ident, None
    loc = _one(conn, "MATCH (l:LocationNode {id: $i}) RETURN l.id, l.type",
               {"i": ident})
    if not loc:
        return None, None
    from db import sites
    hidden = sites.hidden_ids(conn)
    if hidden and (loc[0] in hidden
                   or (str(loc[0]).endswith("_scene")
                       and str(loc[0])[:-len("_scene")] in hidden)):
        return None, None
    caps = _cap_map(conn)
    tiers = sv.tier_name

    def pick(lid, ltype):
        cands = caps.get(lid) or []
        if not cands:
            return None
        want = _LOC_WANTS.get(ltype)
        for t in cands:
            if tiers.get(t) == want:
                return t
        return sorted(cands, key=lambda t: (
            de.TIER_ORDER.get(tiers.get(t, ""), 0), t))[0]

    t = pick(loc[0], loc[1])
    if t:
        return t, {"kind": "location", "id": loc[0], "type": loc[1]}
    # an enclosing place that is a title's capital (a county with no Count
    # title in the graph reads under its duchy)
    frontier = [loc[0]]
    for _hop in range(4):
        up = [(r[0], r[1]) for r in _rows(
            conn, "MATCH (p:LocationNode)-[:CONTAINS]->(l:LocationNode) "
                  "WHERE l.id IN $ids RETURN DISTINCT p.id, p.type ORDER BY p.id",
            {"ids": frontier})]
        if hidden:
            up = [(lid, lt) for lid, lt in up if lid not in hidden]
        if not up:
            break
        for lid, ltype in up:
            t = pick(lid, ltype)
            if t:
                return t, {"kind": "enclosing", "id": loc[0], "type": loc[1],
                           "via": lid}
        frontier = [lid for lid, _lt in up]
    return None, None


# ---------------------------------------------------------------- the pieces

def _holder_block(conn, sv, tid, today, table_people=None, known=True):
    cid = sv.holder.get(tid)
    if not cid:
        return None, None
    p = (table_people or _people(conn, [cid])).get(cid)
    if not p:
        return None, None
    if not known:
        return None, {"id": "", "name": "", "portrait_url": "", "known": False}
    age = _age(p[1], today)
    from db import ages
    return cid, {"id": cid, "name": p[0], "gender": p[2], "age": age,
                 "minor": bool(ages.is_minor(age)), "placeholder": p[3],
                 "portrait_url": _portrait_url(cid), "known": True}


def _title_ref(sv, table, people, tid):
    if not tid:
        return None
    name, tier = table.get(tid, (tid, ""))
    cid = sv.holder.get(tid)
    return {"id": tid, "name": _plain(name) or name, "label": name,
            "rank": RANK.get(tier, tier),
            "holder_name": (people.get(cid) or ("",))[0] if cid else "",
            "knowledge": rk.TIER_WORDS[sv.tier(tid)]}


def _hierarchy(sv, table, people, tid):
    liege = sv.liege.get(tid)
    # a demesne sub-title (a king's seat duchy, a duke's seat county) answers to the
    # holder's liege above his top title: skip every rung the same man holds, and
    # expand a self-held child into its own children (a sheet never lists the holder
    # as his own vassal)
    me = sv.holder.get(tid)
    if me:
        while liege and sv.holder.get(liege) == me:
            liege = sv.liege.get(liege)
    chain = [t for t in sv.chain_up(tid) if not me or sv.holder.get(t) != me]
    kids, stack, seen = [], list(sv._kids.get(tid, ())), set()
    while stack:
        k = stack.pop()
        if k in seen:
            continue
        seen.add(k)
        if me and sv.holder.get(k) == me:
            stack.extend(sv._kids.get(k, ()))
        else:
            kids.append(k)
    vassals = sorted(kids, key=_sort_key(
        {t: v[1] for t, v in table.items()}, {t: v[0] for t, v in table.items()}))
    return {
        "liege": _title_ref(sv, table, people, liege),
        "chain": [_title_ref(sv, table, people, t) for t in chain],
        "de_jure": _title_ref(sv, table, people, sv.dj_liege.get(tid)),
        "vassals": [_title_ref(sv, table, people, t) for t in vassals],
    }


def _wars_block(conn, sv, table, people, tid, wars):
    from db import war_catalog
    from db import war_engine
    chain = [tid] + sv.chain_up(tid)
    kp_fn = getattr(war_engine, "kings_peace_why", None)
    pid = getattr(sv, "pid", None) or rk.player_id(conn)
    out = []
    for w in wars:
        for role, mine, theirs in (
                ("attacker", w["attacker_title"], w["defender_title"]),
                ("defender", w["defender_title"], w["attacker_title"])):
            foe = "defender" if role == "attacker" else "attacker"
            # Realm Statecraft 3.2 (Argon F8): the allies on each side are
            # heraldry too - the wars of a house include the wars it joined.
            allies_mine = war_engine.war_allies(w, role)
            ally_hit = next((a for a in allies_mine if a in chain), None)
            if mine not in chain and ally_hit is None:
                continue
            cb = war_catalog.CBS.get(w["cb"]) or {}
            kp_ok, kp_why = (False, "")
            if kp_fn and pid and (w.get("private") or war_engine._det(w.get("detail")).get("private")):
                try:
                    kp_ok, kp_why = kp_fn(conn, pid, w["id"], sv.day)
                except Exception:
                    kp_ok, kp_why = False, ""
            out.append({
                "id": w["id"], "role": role,
                "as_ally": mine not in chain,
                "via_liege": (mine != tid) if mine in chain else (ally_hit != tid),
                "cause": cb.get("name") or "a quarrel",
                "status": w["status"], "holy": bool(w.get("holy")),
                "since": _date_words(w.get("started_day") or 0),
                "against": _title_ref(sv, table, people, theirs),
                "goal": _title_ref(sv, table, people, w.get("goal_title")),
                "leader": _title_ref(sv, table, people, mine),
                "can_kings_peace": bool(kp_ok), "kings_peace_why": str(kp_why or ""),
                "allies": {
                    "ours": [_title_ref(sv, table, people, a) for a in allies_mine],
                    "theirs": [_title_ref(sv, table, people, a)
                               for a in war_engine.war_allies(w, foe)]},
            })
    return out


def _alliances_block(conn, sv, table, people, tid, pid):
    """The realm's standing alliances (DERIVED by db/alliances: a pact whose
    marriage or promise still binds the two houses). Only a realm's own crown
    title carries the pacts. via_bond names the bound pair as the lord knows
    them; can_call / can_break are the lord's own doors, true only for his
    own realm."""
    from db import alliances
    from db import diplomacy
    if alliances.realm_key(conn, tid) != tid:
        return []
    from db import contact_engine
    mine = tid in set(sv.held.get(pid) or [])
    consents = alliances.load_state(conn).get("consents") or {}
    out = []
    for row in alliances.rows_for(conn, tid):
        a = row["ally_top"]
        ref = _title_ref(sv, table, people, a) or {}
        bond = row.get("bond") or {}
        names = [("you" if bond[k] == pid else diplomacy.label_of(conn, pid, bond[k]))
                 for k in ("a", "b") if bond.get(k)]
        kind = bond.get("kind") or ""
        # the minor fence's word: a promise with a child in it is no betrothal
        if kind == "betrothed" and bond.get("a") and bond.get("b") \
                and contact_engine.romance_barred(conn, bond["a"], bond["b"]):
            kind = "promised"
        since = (consents.get(alliances.pair_key(tid, a)) or {}).get("since")
        out.append(dict(ref, title_id=a, via_bond=names,
                        since=_date_words(since) if since else "",
                        bond_kind=kind,
                        can_call=bool(mine and alliances.can_call(conn, a)[0]),
                        can_break=bool(mine)))
    return out


# The ruler AI's month (wave 3, 3.3): what his steward is about, in words, at
# KNOWN. A key the AI may grow later reads as nothing rather than as a guess.
FOCUS_WORDS = {
    "treasury": "{his} steward is filling the chest",
    "building": "{his} steward is building",
    "arming": "{he} is arming",
    "war": "{his} mind is on war",
    "courting": "{he} is seeking matches for {his} house",
}

_LIVE_INST = ("riding", "arrived")
_DIPLO_KINDS = ("match_offer", "alliance_offer", "call_to_arms",
                "ransom_demand", "price_demand", "price_reply",
                "war_warning", "war_warning_reply", "kings_peace",
                "kings_peace_reply", "rising_demand")


def _focus(conn, top, gender):
    """{key, line} for the realm's ruler AI focus, or None. The ruler AI is
    built by another wave-3 agent: read lazily so this goes live when
    db/ruler_ai.py lands, and is silent until then."""
    try:
        from db import ruler_ai
    except ImportError:
        return None
    try:
        key = ruler_ai.focus_of(conn, top)
    except Exception as exc:
        print(f"[rulers] focus read skipped: {exc}")
        return None
    words = FOCUS_WORDS.get(str(key or ""))
    if not words:
        return None
    fem = str(gender or "").lower().startswith("f")
    he, his = ("she", "her") if fem else ("he", "his")
    line = words.format(he=he, his=his)
    return {"key": key, "line": line[:1].upper() + line[1:] + "."}


def _house_bonds(conn, pid, mine_ruler, their_ruler):
    """Every live marriage and promise binding the lord's close kin to the
    other ruler's: [{a, b, a_cid, b_cid, kind}] where kind is 'married',
    'betrothed', or 'promised' (a child or a soul of unknown years is party -
    the minor fence's own word; never 'betrothed' for a child)."""
    from db import kin, diplomacy, contact_engine
    if not mine_ruler or not their_ruler or mine_ruler == their_ruler:
        return []
    ka = sorted(kin.close_kin(conn, mine_ruler))
    kb = sorted(kin.close_kin(conn, their_ruler))
    if not ka or not kb:
        return []
    out, seen = [], set()
    for rel, kind in (("MARRIED_TO", "married"), ("BETROTHED_TO", "betrothed")):
        try:
            rows = _rows(conn, f"MATCH (a:Character)-[:{rel}]-(b:Character) "
                               f"WHERE a.id IN $A AND b.id IN $B "
                               f"RETURN DISTINCT a.id, b.id ORDER BY a.id, b.id",
                         {"A": ka, "B": kb})
        except Exception:
            rows = []          # BETROTHED_TO is a lazy table on an old world
        for a, b in rows:
            if (a, b) in seen:
                continue
            seen.add((a, b))
            k = kind
            if kind == "betrothed" and contact_engine.romance_barred(conn, a, b):
                k = "promised"
            out.append({"a_cid": a, "b_cid": b, "kind": k,
                        "a": "you" if a == pid else diplomacy.label_of(conn, pid, a),
                        "b": diplomacy.label_of(conn, pid, b)})
    return out


def _truce_with(conn, a_top, b_top, today):
    """The latest live truce between two realm tops: date words, or None."""
    if not a_top or not b_top or a_top == b_top:
        return None
    try:
        rows = _rows(conn, "MATCH (x:TitleNode)-[tr:TRUCE_WITH]-(y:TitleNode) "
                           "WHERE x.id = $a AND y.id = $b RETURN tr.until_day",
                     {"a": a_top, "b": b_top})
    except Exception:
        return None
    live = [int(r[0]) for r in rows if r[0] is not None and int(r[0]) >= today]
    if not live:
        return None
    until = max(live)
    return {"until_day": until, "until": _date_words(until)}


def _my_envoy_at(conn, pid, their_key, today):
    """The lord's own resident envoy at that court: {name, cid, at_court} or
    None (the match form's 'by our envoy at their court')."""
    from db import diplomacy
    for e in diplomacy.envoys_of(conn, pid):
        if e.get("to_top") != their_key or e.get("state") != "posted":
            continue
        return {"cid": e.get("cid") or "",
                "name": diplomacy.label_of(conn, pid, e.get("cid")),
                "at_court": today >= int(e.get("arrive_day") or 0)}
    return None


def _instruments_between(conn, pid, their_ruler, today):
    """(out, in): the lord's own instruments to that ruler still riding or
    awaiting an answer, and theirs awaiting his (with the answer chips)."""
    from db import diplomacy
    out, inn = [], []
    if not their_ruler:
        return out, inn
    st = diplomacy.load_state(conn)
    for iid in sorted(st.get("instruments") or {}):
        i = st["instruments"][iid]
        if i.get("kind") not in _DIPLO_KINDS or i.get("state") not in _LIVE_INST:
            continue
        if i.get("from_cid") == pid and i.get("to_cid") == their_ruler:
            riding = i.get("state") == "riding"
            left = max(0, int(i.get("arrive_day") or 0) - today) if riding else 0
            out.append({"inst_id": iid, "kind": i["kind"],
                        "line": diplomacy.narrate(conn, i),
                        "riding": riding, "days_left": left})
    for p in diplomacy.pending_for(conn, pid, known_only=True):
        inst = (st.get("instruments") or {}).get(p["inst_id"]) or {}
        if inst.get("from_cid") == their_ruler and p["kind"] in _DIPLO_KINDS:
            inn.append({"inst_id": p["inst_id"], "kind": p["kind"],
                        "line": p["line"], "answers": p["answers"]})
    return out, inn


def _calls_for(conn, ally_key):
    """[{war_id, line, side, why}] - each live war the lord LEADS, and whether
    this ally may be called into it now ('' = yes; else the reason)."""
    from db import alliances, war_engine as we
    out = []
    ctx = we.WarContext(conn, alliances._today(conn))
    for w in we.active_wars(conn):
        side = we._player_belligerent(conn, w)
        if not side:
            continue
        foe = w["defender_title"] if side == "attacker" else w["attacker_title"]
        why = alliances.call_why(conn, w, side, ally_key, ctx)
        out.append({"war_id": w["id"], "side": side,
                    "line": (f"Your war upon {alliances.title_name(conn, foe)}"
                             if side == "attacker" else
                             f"Your defence against {alliances.title_name(conn, foe)}"),
                    "why": why})
    return out


def _diplomacy_block(conn, sv, tid, pid, holder, tier):
    """The Diplomacy leaf's 'between your house and theirs' (Realm Statecraft
    wave 3, 3.4 / Argon F14). Public at every tier: a pact, a marriage and a
    truce are heraldry, and a letter rides whether or not the lord can judge
    their mind (the odds say so). The ruler AI's focus waits for KNOWN."""
    from db import alliances, war_engine as we
    today = sv.day
    their_ruler = sv.holder.get(tid)
    their_key = alliances.realm_key(conn, tid)
    _pid, my_top, _kind = we._player_war_title(conn)
    my_key = alliances.realm_key(conn, my_top) if my_top else ""
    mine = bool(my_key and their_key == my_key)
    crown = their_key if their_key != tid else ""
    out = {"realm_top": their_key, "crown": crown,
           "crown_name": alliances.title_name(conn, crown) if crown else "",
           "mine": mine, "ruler": their_ruler or "",
           "allied": False, "bonds": [], "truce": None, "offer_why": "",
           "can_propose": False, "propose_why": "", "envoy": None,
           "pending_out": [], "pending_in": [], "calls": [], "can_break": False,
           "focus": None, "can_warn": False, "warn_why": "", "warning_out": None}
    if mine or not their_ruler or their_ruler == pid:
        out["propose_why"] = ("a match is made with another house" if mine or their_ruler == pid
                              else "the seat stands empty")
        return out
    out["can_propose"] = True
    out["bonds"] = _house_bonds(conn, pid, pid, their_ruler)
    out["truce"] = _truce_with(conn, my_key, their_key, today)
    out["envoy"] = _my_envoy_at(conn, pid, their_key, today)
    out["pending_out"], out["pending_in"] = _instruments_between(
        conn, pid, their_ruler, today)
    if my_key:
        out["allied"] = alliances.allied(conn, my_key, their_key)
        out["offer_why"] = alliances.offer_why(conn, my_key, their_key)
        if out["allied"]:
            out["can_break"] = True
            out["calls"] = _calls_for(conn, their_key)
        try:
            from db import war_warning as _ww
            cw, cwhy = _ww.warn_why(conn, my_key, their_key, today)
            out["can_warn"], out["warn_why"] = bool(cw), str(cwhy or "")
            if callable(getattr(_ww, "warning_out_for", None)):
                out["warning_out"] = _ww.warning_out_for(conn, pid, their_ruler, today)
        except ImportError:
            pass
        except Exception as exc:
            print(f"[rulers] warn_why skipped: {exc}")
        if out["warning_out"] is None:
            wout = next((x for x in out["pending_out"] if x.get("kind") == "war_warning"), None)
            if wout:
                dl = int(wout.get("days_left") or 0)
                out["warning_out"] = {"id": wout["inst_id"], "state": "riding" if wout["riding"] else "arrived",
                                      "answer": "", "sent_day": 0, "arrive_day": today + dl,
                                      "days_left": dl, "riding": bool(wout["riding"])}
    else:
        out["offer_why"] = "you hold no banner of your own"
    if tier >= rk.KNOWN:
        out["focus"] = _focus(conn, their_key, (holder or {}).get("gender"))
    return out


def _family(holder_id):
    """The dossier/tree endpoints' own shape logic, called not copied."""
    if not holder_id:
        return None
    try:
        import player_api
        return player_api.character_tree(holder_id)
    except HTTPException:
        return None
    except Exception as exc:
        print(f"[rulers] family tree skipped for {holder_id}: {exc}")
        return None


def _levels(sv, table, religion, tid):
    """The state religion at every level of the tree: this title, its de facto
    lieges and its de jure parents - so a heretic count under a pious king
    reads at a glance."""
    seen, out = set(), []
    chain = [tid] + sv.chain_up(tid)
    cur, hop = sv.dj_liege.get(tid), 0
    while cur and hop < 6:
        chain.append(cur)
        cur = sv.dj_liege.get(cur)
        hop += 1
    top_faith = None
    for t in chain:
        if t in seen:
            continue
        seen.add(t)
        name, tier = table.get(t, (t, ""))
        r = religion.get(t)
        out.append({"title_id": t, "name": _plain(name) or name,
                    "rank": RANK.get(tier, tier),
                    "religion": ({"id": r[0], "name": r[1]} if r else None)})
    top = sv.realm_top(tid)
    tr = religion.get(top)
    top_faith = tr[0] if tr else None
    mine = religion.get(tid)
    return out, bool(top_faith and mine and mine[0] != top_faith and top != tid)


FERVOUR = [(80, "zealous"), (60, "fervent"), (35, "steady"), (0, "lukewarm")]


def _fervour_word(v):
    for floor, word in FERVOUR:
        if v >= floor:
            return word
    return FERVOUR[-1][1]


def _folk_sentence(shares):
    """shares: [(name, fraction)] largest first -> a fixed-narration line."""
    if not shares:
        return "The folk's faith is not known."
    lead, frac = shares[0]
    if frac >= 0.9:
        s = f"Nearly all follow {lead}"
    elif frac >= 0.6:
        s = f"Most follow {lead}"
    elif frac >= 0.4:
        s = f"Many follow {lead}"
    else:
        s = f"The folk are divided, {lead} the largest"
    if len(shares) > 1 and shares[1][1] >= 0.08:
        second, f2 = shares[1]
        s += (f", {second} many" if f2 >= 0.25 else f", a few keep {second}")
    return s + "."


def _folk_from_snapshot(conn, snap):
    """The folk block from a snapshot's "fs" ([[religion id, pct]], largest
    first) -> the realm_knowledge.folk_faith shape, or None. Names are read
    now (the store holds ids)."""
    fs = [x for x in (snap.get("fs") or []) if isinstance(x, list) and len(x) == 2]
    if not fs:
        return None
    names = {r[0]: r[1] for r in _rows(
        conn, "MATCH (r:ReligionNode) WHERE r.id IN $ids RETURN r.id, r.name "
              "ORDER BY r.id", {"ids": sorted({x[0] for x in fs})})}
    return {"n": int(snap.get("fn") or 0),
            "shares": [(x[0], names.get(x[0], x[0]), int(x[1]) / 100.0)
                       for x in fs],
            "fervour": int(snap.get("fv") or 0)}


def _seat_county(conn, sv, tid):
    if tid in sv.cap:
        return sv.cap[tid]
    from db import manpower
    return manpower.county_of_title(conn, tid)


def _county_ref(conn, county):
    if not county:
        return None
    row = _one(conn, "MATCH (l:LocationNode {id: $i}) RETURN l.id, l.name, l.type",
               {"i": county})
    return {"id": row[0], "name": row[1] or row[0], "type": row[2]} if row else None


def _exports(conn, sv, tid):
    from db import merchant_travel, trade_catalog
    counties = sorted({sv.cap[t] for t in sv.subtree(tid) if t in sv.cap})
    counties = counties[:MAX_EXPORT_COUNTIES]
    goods = set()
    for c in counties:
        try:
            goods.update(merchant_travel.produce_of_county(conn, c))
        except Exception:
            continue
    out = []
    for g in sorted(goods):
        try:
            out.append(trade_catalog.good_name(g).split(",")[0].strip())
        except Exception:
            out.append(g)
    return out


def _good_ref(g):
    from db import econ_catalog as ec
    return {"good": g, "name": ec.good_name(g)}


def _trade_block(conn, pid, tid, today):
    """The embassy's official picture (rk.trade_of): good ids with names, the barns'
    food band key, its date and whether it has gone stale. None when no embassy
    has brought one that still holds. WORDS ONLY - no count, price or stock."""
    t = rk.trade_of(conn, pid, tid, today)
    if t is None:
        return None
    pic = t["picture"]
    return {"gluts": [_good_ref(g) for g in pic.get("gluts") or []],
            "lacks": [_good_ref(g) for g in pic.get("lacks") or []],
            "craves": [_good_ref(g) for g in pic.get("craves") or []],
            "barns": pic.get("barns") or None,
            "date": _date_words(t["day"]), "age_days": t["age"],
            "fresh": t["fresh"]}


def _secret_label(kind):
    """The deed kind's plain label ('A theft', 'An affair'...) - the deeds window's own words."""
    try:
        import deeds_api
        return deeds_api.kind_label(kind)
    except Exception:
        return ""


def _secrets_block(conn, pid, tid):
    """The secrets a spymaster brought home from this court (rk.secrets_from): the
    soul it concerns (named only if the lord knows the name), its kind token and the
    Deed id (`summary_key`) whose text the soul's dossier shows now it is known."""
    from db import name_knowledge
    secrets = rk.secrets_from(conn, pid, tid)
    if not secrets:
        return []
    cids = sorted({r["about_cid"] for r in secrets if r.get("about_cid")})
    names = ({row[0]: (row[1] or "") for row in _rows(
        conn, "MATCH (c:Character) WHERE c.id IN $ids RETURN c.id, c.name",
        {"ids": cids})} if cids else {})
    named = name_knowledge.named_set(conn, pid) if (pid and names) else set()
    out = []
    for r in secrets:
        ac = r["about_cid"]
        known = (ac in names and bool(pid and ac)
                 and (ac == pid or named is None or ac in named))
        out.append({"about_cid": ac,
                    "about_name": names[ac] if known else None,
                    "kind": r["kind"], "kind_label": _secret_label(r["kind"]),
                    "summary_key": r["summary_key"], "date": _date_words(r["day"])})
    return out


def _temperament(conn, pid, holder_id, minor):
    """Words, and only once the PERSON is known: the dossier's own rule is the
    "trait" fact (character_dossier: `traits ... if knows("trait")`). A babe's
    temper is never described (memory-prose law). Hidden traits colour the
    words only when the "hidden_trait" fact is learned too."""
    if not holder_id or minor:
        return None
    from db import familiarity, temperament
    learned = familiarity.learned_facts(conn, pid, holder_id)
    if "trait" not in learned:
        return None
    row = _one(conn, "MATCH (c:Character {id: $id}) RETURN c.visible_traits, "
                     "c.hidden_traits, c.values, coalesce(c.outlook, 50)",
               {"id": holder_id})
    if not row:
        return None
    vis, hid, adm, outlook = row
    vals = temperament._vals(holder_id, vis,
                             hid if "hidden_trait" in learned else [],
                             adm, outlook)
    return temperament.archetype_words(vals)


def _render_figures(conn, snap, report=None):
    """The sheet's REAL figures block from a realm_knowledge.snapshot_figures
    dict - the SAME reader for the live read and for a dated report, so a
    report shows every field a live read would. A field the snapshot does
    not hold (an old two-figure report) reads None. Hosts stay a band (the
    army word, not a count): "mil" never leaves this module as a number."""
    from db import finance_military as fmil, finance_works as fw
    from db import finance_model as fm
    gold = snap.get("gold")
    companies = None
    if snap.get("co") is not None:
        companies = []
        for c in snap["co"]:
            cid_, kind, name, size, drill = (list(c) + [None] * 5)[:5]
            spec = fmil.COMPANY_KINDS.get(kind) or {}
            companies.append({"id": cid_, "kind": kind,
                              "label": spec.get("label") or kind,
                              "name": name, "size": size, "drill": drill})
    renders = None
    if snap.get("rn"):
        renders = {"date": _date_words(snap["rn"][0]), "net": int(snap["rn"][1]),
                   "net_s": fm.fmt_lsd(int(snap["rn"][1]))}
    works = None
    if snap.get("wb") is not None:
        built = [{"key": k, "name": fw.WORKS[k]["name"], "condition": int(cond)}
                 for k, cond in snap["wb"] if k in fw.WORKS]
        act = snap.get("wa")
        works = {"built": sorted(built, key=lambda x: x["key"]),
                 "active": ({"key": act, "name": fw.WORKS[act]["name"]}
                            if act in fw.WORKS else None)}
    # The hidden picture (scarcity v2.8): stores in months, the prices of its short and
    # craved goods, its debt status. A snapshot without them (an older report) reads None.
    from db import council_intel, econ_catalog as ec
    prices = None
    if snap.get("pr") is not None:
        prices = [{"good": g, "name": ec.good_name(g), "price_d": int(p)}
                  for g, p in snap["pr"] if g in ec.GOODS]
    debt = None
    if snap.get("dt"):
        debt = {"status": snap["dt"][0], "project_loan": bool(snap["dt"][1])}
    # unrest is a BAND KEY here, as everywhere (scarcity v2.11): the number never leaves
    out = {"mode": "live", "levy_pool": snap.get("lv"), "companies": companies,
           "knights": snap.get("kn"),
           "treasury": int(gold) if gold is not None else None,
           "treasury_s": fm.fmt_lsd(int(gold)) if gold is not None else None,
           "renders": renders,
           "unrest_band": (council_intel.unrest_band(snap["un"])
                           if snap.get("un") is not None else None),
           "works": works,
           "stores_months": snap.get("sm"), "prices": prices, "debt": debt}
    if report is not None:
        out["mode"] = "report"
        out["report"] = {"day": report["day"], "date": _date_words(report["day"]),
                         "age_days": report["age"],
                         "line": f"a report of {_date_words(report['day'])}"}
    return out


RANK_TIER = {"county": "Count", "duchy": "Duke", "kingdom": "King",
             "empire": "Emperor"}


def _at_rank(sv, tid, rank):
    """(title, route) for a map click read at a map mode's rank: the title
    itself or the first DE FACTO lord above it (DE_FACTO_VASSAL_OF, the real
    chain, not the de jure map) of that rank; none of that rank in the chain
    (an independent count in duchy mode) -> the highest title in the chain."""
    want = RANK_TIER.get(rank)
    if not want:
        return tid, "direct"
    if sv.tier_name.get(tid) == want:
        return tid, "rank"
    chain = sv.chain_up(tid)
    for t in chain:
        if sv.tier_name.get(t) == want:
            return t, "rank"
    return (chain[-1] if chain else tid), "highest"


def build_sheet(conn, ident, rank=""):
    pid = rk.player_id(conn)
    if not pid:
        raise HTTPException(status_code=404, detail="No player")
    sv = rk.Survey(conn, pid)
    tid, via = resolve(conn, sv, ident)
    if not tid:
        raise HTTPException(status_code=404, detail="No such realm")
    rank = (rank or "").strip().lower()
    if rank:
        if rank not in RANK_TIER:
            raise HTTPException(status_code=400, detail="No such rank")
        # A map click opens the DE FACTO realm at the map mode's rank; the
        # county the click landed in stays `county` ("Show the county").
        base = tid
        tid, route = _at_rank(sv, tid, rank)
        via = dict(via or {"kind": "title", "id": ident, "type": "Title"})
        via.update({"rank": rank, "route": route, "from_title": base})
    table = _title_table(conn)
    today = sv.day
    mine = set(sv.held.get(pid) or [])
    serves = set()
    for t in mine:
        serves.update(sv.chain_up(t))
    serves -= set(mine)   # a duke's own duchy is not "his liege" (he holds it too)
    holder_id = sv.holder.get(tid)
    from db import deeds
    namer = deeds.viewer_namer(conn, pid)
    if holder_id:
        namer.prefetch([holder_id])
    known_holder = bool(
        holder_id and (holder_id == pid or tid in mine or tid in serves
                       or namer.knows(holder_id) or sv.tier(tid) >= rk.KNOWN)
    )
    related = [holder_id, sv.holder.get(sv.liege.get(tid) or "")]
    related += [sv.holder.get(t) for t in sv._kids.get(tid, ())]
    related += [sv.holder.get(t) for t in sv.chain_up(tid)]
    related += [sv.holder.get(sv.dj_liege.get(tid) or "")]
    wars, _tops = _war_tops(conn, pid, sv, mine)
    related += [sv.holder.get(w["attacker_title"]) for w in wars]
    related += [sv.holder.get(w["defender_title"]) for w in wars]
    related += [sv.holder.get(w.get("goal_title") or "") for w in wars]
    # the allies' holders too (Realm Statecraft 3.2): the war block names them
    from db import war_engine as _we, alliances as _al
    for w in wars:
        for side in ("attacker", "defender"):
            related += [sv.holder.get(a) for a in _we.war_allies(w, side)]
    pact_tops = []
    try:
        pact_tops = _al.allies_of(conn, tid) if _al.realm_key(conn, tid) == tid else []
    except Exception as exc:
        print(f"[rulers] alliances read skipped: {exc}")
    related += [sv.holder.get(a) for a in pact_tops]
    people = _people(conn, [c for c in related if c])
    hid, holder = _holder_block(conn, sv, tid, today, people, known=known_holder)
    # The Word W7d: every other ruler the sheet names (liege, chain,
    # vassals, the sides of a war, allies) is named only if the lord knows
    # them - his own liege chain always. The rest go nameless ('').
    namer.prefetch([c for c in people if c])
    chain_holders = {sv.holder.get(t) for t in (mine | serves)}
    chain_holders |= {sv.holder.get(t) for t in sv.tier_name
                      if sv.tier(t) >= rk.KNOWN}
    people = {c: (v if (c == pid or c in chain_holders or namer.knows(c))
                  else ("",) + tuple(v[1:]))
              for c, v in people.items()}

    tier = sv.tier(tid)
    live_real = tier == rk.REAL and sv.why(tid) in ("own", "vassal")
    report = sv.report(tid) if tier == rk.REAL and not live_real else None
    name, rank_t = table.get(tid, (tid, ""))
    religion = _state_religions(conn)
    levels, heretic = _levels(sv, table, religion, tid)
    county = via["id"] if via and via["type"] == "County" else _seat_county(
        conn, sv, tid)

    sheet = {
        "id": tid, "name": _plain(name) or name, "label": name,
        "rank": RANK.get(rank_t, rank_t), "tier": rank_t,
        "knowledge": {"tier": rk.TIER_WORDS[tier], "why": sv.why(tid)},
        "held": tid in mine, "serves": tid in serves,
        "resolved": via,
        "holder": holder, "vacant": holder is None,
        "county": _county_ref(conn, county),
        "hierarchy": _hierarchy(sv, table, people, tid),
        "wars": _wars_block(conn, sv, table, people, tid, wars),
        "family": _family(hid),
        "religion": {"state": ({"id": religion[tid][0], "name": religion[tid][1]}
                               if tid in religion else None),
                     "levels": levels, "heretic": heretic},
    }
    try:
        sheet["diplomacy"] = _diplomacy_block(conn, sv, tid, pid, holder, tier)
    except Exception as exc:
        print(f"[rulers] diplomacy block skipped: {exc}")
        sheet["diplomacy"] = None
    # Intelligence (Epic C6): what word has brought of this realm's war
    # preparation, and who of the lord's own is placed there. Before the KNOWN
    # gate on purpose: an informer's report on an unvisited neighbour, and an
    # agent placed in a court the lord knows nothing else of, still show.
    try:
        sheet["war_intent"] = _intent_block(conn, pid, tid, sv, table)
    except Exception as exc:
        print(f"[rulers] war_intent block skipped: {exc}")
        sheet["war_intent"] = None
    try:
        sheet["your_spies"] = _spies_at_court_block(conn, pid, tid, sv.day)
    except Exception as exc:
        print(f"[rulers] your_spies block skipped: {exc}")
        sheet["your_spies"] = {"agents": [], "informers": [], "known_plots": []}
    if tier < rk.KNOWN:
        return sheet

    # ------------------------------------------------------------- KNOWN
    if report is not None:
        # The snapshot, not the live store: the bands speak the report's day.
        fig = report["figures"]
        army = rk.band_of(fig.get("mil", 0), "army") if "mil" in fig else None
        wealth = (rk.band_of(fig.get("gold", 0), "treasury")
                  if "gold" in fig else None)
    else:
        trow = _one(conn, "MATCH (t:TitleNode {id: $t}) RETURN "
                          "coalesce(t.military_strength, 0), coalesce(t.gold, 0)",
                    {"t": tid})
        # the SAME rule as the spy's report: every title the holder holds
        army = (rk.band_of(rk.holder_mil(conn, tid, sv), "army")
                if trow else None)
        wealth = rk.band_of(trow[1], "treasury") if trow else None
    sheet["army"] = army
    sheet["wealth"] = wealth
    sheet["exports"] = _exports(conn, sv, tid)
    # What a spy brought home from this court stays the lord's (a reported realm is KNOWN for good).
    try:
        sheet["secrets"] = _secrets_block(conn, pid, tid)
    except Exception as exc:
        print(f"[rulers] secrets block skipped: {exc}")
        sheet["secrets"] = []
    # The plots this lord KNOWS of at this court (Epic C5): only what he has learned (KNOWS_DEED) or leads.
    try:
        from db import plot_schemes as _ps
        sheet["known_plots"] = _ps.known_plots_at_court(conn, pid, tid, sv.holder.get(tid), sv)
    except Exception as exc:
        print(f"[rulers] known_plots block skipped: {exc}")
        sheet["known_plots"] = []
    try:
        sheet["trade"] = _trade_block(conn, pid, tid, sv.day)
    except Exception as exc:
        print(f"[rulers] trade block skipped: {exc}")
        sheet["trade"] = None
    try:
        sheet["alliances"] = _alliances_block(conn, sv, table, people, tid, pid)
    except Exception as exc:
        print(f"[rulers] alliances block skipped: {exc}")
        sheet["alliances"] = []
    snap = None
    if report is not None:
        snap = report["figures"]
    elif tier >= rk.REAL:
        snap = rk.snapshot_figures(conn, tid, sv)
    if snap and snap.get("fs"):
        folk = _folk_from_snapshot(conn, snap)
    elif report is not None or snap is None:
        # KNOWN only (or an old two-figure report): the folk as they stand.
        folk = rk.folk_faith(conn, county if rank_t == "Count" else
                             _seat_county(conn, sv, tid))
    else:
        folk = None
    sheet["religion"]["folk"] = (
        {"sentence": _folk_sentence([(n, f) for _r, n, f in folk["shares"]]),
         "fervour": _fervour_word(folk["fervour"])} if folk else None)
    sheet["temperament"] = _temperament(
        conn, pid, hid, bool(holder and holder.get("minor")))
    from db import skills
    sheet["skills"] = skills.dossier_skills(conn, pid, hid) if hid else []
    if tier < rk.REAL:
        return sheet

    # -------------------------------------------------------------- REAL
    # One reader for both: a live snapshot, or the dated one a spy brought
    # home (every field the live read has, as it stood that day).
    sheet["figures"] = _render_figures(conn, snap, report)
    if folk and snap.get("fs"):
        sheet["religion"]["shares"] = [
            {"id": r, "name": n, "pct": int(round(f * 100))}
            for r, n, f in folk["shares"]]
    return sheet


# ----------------------------------------------------------------- the routes

@router.get("/api/rulers/index")
def rulers_index():
    conn = _live()
    if conn is None:
        return {"titles": [], "roots": [], "me": {"id": None, "titles": [],
                                                  "liege": None}}
    try:
        return build_index(conn)
    except Exception as exc:
        print(f"[rulers] index error: {exc}")
        raise HTTPException(status_code=500, detail="the heralds lost the roll")


@router.get("/api/rulers/{ident}")
def ruler_sheet(ident: str, rank: str = ""):
    conn = _live()
    if conn is None:
        raise HTTPException(status_code=404, detail="No world")
    try:
        return build_sheet(conn, ident, rank)
    except HTTPException:
        raise
    except Exception as exc:
        print(f"[rulers] sheet error for {ident}: {exc}")
        raise HTTPException(status_code=500, detail="the heralds lost the roll")


@router.get("/api/world/holy_sites")
def holy_sites_view():
    """Scarcity v2.18 B: every faith's holy sites (the Rulers window's Faith section and the map
    markers). Public knowledge: a great church and its shrines are on every pilgrim's lips. Reads
    only. {"sites": [{loc, faith, faith_name, rank, name, relic, county, county_name, x, y}]}."""
    conn = _live()
    if conn is None:
        raise HTTPException(status_code=404, detail="No world")
    try:
        from db import holy_sites
        return holy_sites.view(conn)
    except Exception as exc:
        print(f"[rulers] holy sites error: {exc}")
        raise HTTPException(status_code=500, detail="the heralds lost the roll")


def build_faith_map(conn):
    """The Faith map mode (marriage under strain P6, user 11-02): each county the lord KNOWS
    (realm_knowledge tier >= KNOWN - the Rulers window's own gate) by the official faith of its
    count's title, which the heralds name in public. An unknown county is absent (bare land on
    the map). The folk's own mix stays in the Rulers window. Two queries, read-only.
    -> {"counties": {county_id: faith_id}, "faiths": [{id, name, symbol}] (the faiths shown)}."""
    from db import econ_step, religion_catalog as cat
    pid = rk.player_id(conn)
    if not pid:
        return {"counties": {}, "faiths": []}
    sv = rk.survey_cached(conn, pid)
    tmap = econ_step._county_titles_map(conn)
    rel = _state_religions(conn)
    # Conversion O4: where the lord knows a county WELL (realm_knowledge REAL: his own lands, his
    # vassals, a fresh report) the map shows what its FOLK mostly keep, from the stored monthly tally
    # (faith_policy; never counted here - a county with no stored tally keeps its official faith).
    try:
        from db import faith_policy as fp
        tallies = (fp.load(conn).get(fp.TALLY_KEY) or {})
    except Exception:
        fp, tallies = None, {}
    out, folk, shown = {}, {}, {}
    for county in sorted(tmap):
        tid = tmap[county]
        if sv.tier(tid) < rk.KNOWN or tid not in rel:
            continue
        rid = cat.resolve_id(rel[tid][0])
        out[county] = rid
        shown.setdefault(rid, rel[tid][1])
        ent = tallies.get(tid) if fp is not None and sv.tier(tid) >= rk.REAL else None
        maj = fp._plurality(dict(ent.get("t") or {})) if ent else None
        if maj and cat.resolve_id(maj) != rid:
            maj = cat.resolve_id(maj)
            folk[county] = maj
            shown.setdefault(maj, (cat.get(maj) or {}).get("name") or maj)
    faiths = [{"id": rid, "name": (cat.get(rid) or {}).get("name") or nm,
               "symbol": cat.symbol_of(rid)} for rid, nm in sorted(shown.items())]
    return {"counties": out, "folk": folk, "faiths": faiths}


@router.get("/api/world/faith_map")
def faith_map_view():
    conn = _live()
    if conn is None:
        raise HTTPException(status_code=404, detail="No world")
    try:
        return build_faith_map(conn)
    except Exception as exc:
        print(f"[rulers] faith map error: {exc}")
        raise HTTPException(status_code=500, detail="the heralds lost the roll")


class FaithPolicyBody(BaseModel):
    title_id: str
    policy: str


@router.get("/api/faith_policy")
def faith_policy_view():
    """CONVERSION V1: the player's own counties and how each is treated (tolerate / encourage /
    enforce), with the folk's faith as shares (his own land, known well), the official faith, the
    unrest BAND (never a number) and whether a newly-won-land question still waits.
    {"counties": [{title_id, county_id, county, policy, official, official_name, old_faith,
    folk: [{faith, name, share}], majority, same_faith, asked, shocked, unrest_band}]}."""
    conn = _live()
    if conn is None:
        raise HTTPException(status_code=404, detail="No world")
    try:
        from db import faith_policy
        pid = rk.player_id(conn)
        return faith_policy.list_for(conn, pid) if pid else {"counties": []}
    except Exception as exc:
        print(f"[rulers] faith policy view error: {exc}")
        raise HTTPException(status_code=500, detail="the heralds lost the roll")


class FaithChapelBody(BaseModel):
    title_id: str


@router.post("/api/faith_chapel")
def faith_chapel_found(body: FaithChapelBody):
    """CONVERSION O1: found a chapel of the player's faith in one of his counties whose folk keep another
    (the church purse of the county is paid from his chest). {title_id} -> {ok, reason, coin_d, county,
    faith, faith_name, lines}; ok:false carries a reason a player can read. Refused under regency."""
    conn = _live()
    if conn is None:
        raise HTTPException(status_code=404, detail="No world")
    try:
        from db import faith_seeds, regency
        pid = rk.player_id(conn)
        if not pid:
            return {"ok": False, "reason": "You hold no land.", "lines": []}
        if regency.under_regency(conn, pid):
            return {"ok": False, "reason": "The regent holds the seal.", "lines": []}
        r = faith_seeds.found_chapel_player(conn, pid, body.title_id)
        try:
            from db import matters
            matters.bump_epoch()
        except Exception as exc:
            print(f"[rulers] docket epoch not bumped: {exc}")
        return r
    except Exception as exc:
        print(f"[rulers] faith chapel error: {exc}")
        raise HTTPException(status_code=500, detail="the masons lost the plan")


@router.post("/api/faith_policy")
def faith_policy_set(body: FaithPolicyBody):
    """CONVERSION V1: set the policy of one of the player's counties, at any time (the same door the
    docket's newly-won-land matter uses). {title_id, policy: tolerate|encourage|enforce} ->
    {ok, reason, policy, shock, official}; ok:false carries a reason a player can read."""
    conn = _live()
    if conn is None:
        raise HTTPException(status_code=404, detail="No world")
    try:
        from db import faith_policy, regency
        pid = rk.player_id(conn)
        if not pid:
            return {"ok": False, "reason": "You hold no land."}
        if regency.under_regency(conn, pid):
            return {"ok": False, "reason": "The regent holds the seal."}
        r = faith_policy.set_policy(conn, body.title_id, body.policy, pid, faith_policy.today_ord(conn))
        try:
            from db import matters
            matters.bump_epoch()
        except Exception as exc:
            print(f"[rulers] docket epoch not bumped: {exc}")
        return r
    except Exception as exc:
        print(f"[rulers] faith policy set error: {exc}")
        raise HTTPException(status_code=500, detail="the heralds lost the roll")

