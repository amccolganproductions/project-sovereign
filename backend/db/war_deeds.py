"""
war_deeds.py - war is a DEED (Realm Statecraft 1.7; the user, 10-13: "If war
is like a deed, just like deeds there should be people who want it to happen
as well as people wronged by it.").

A declaration is recorded in the Deed store (deeds.py) as `declared_war`:
actor = the attacker's ruler, victim = the defender's ruler, beneficiary = the
claimant when the war presses someone else's claim (a beneficiary, not a
partner: a partner is a DOER and a doer feels no stake). The deed is no crime
and shames no one (KINDS family 'statecraft': not in SHAME_FAMILIES, no
crime_key), so infamy, secrets and the witness lane never see it.

THE STAKE TABLE (points of opinion; stake_of returns points / 30, signed,
and deeds.react moves OPINION_OF by round(30 * w), TRUST_OF by half that).
Every term below is scaled by the cause (war_catalog.CAUSE_JUSTICE: just 0.6,
unjust 1.4) except the bullying:

  WRONGED  the defender ruler        -30 x vengefulness factor (0.5..1.5)
           his spouse/kin            -15   (children, parents, siblings)
  GLAD     the claimant the war presses  +20
           anyone holding a CLAIM_ON the goal title (kin included: claim
           beats kinship, a soul with both takes the stronger)  +20
           a rival / hater of the defender (IS_RIVAL, or opinion of him
           <= -40)  +5, +10 when both
  BULLIED  cb_demand_fealty only: a ruler whose county borders the
           defender's  -5 (unscaled)
  Vassals of the defender: no stake, no reaction.

THE KNOWERS are a bounded set computed at declaration (the defender, his
close kin, the claimants on the goal, living rulers who hate him, and for a
demand of fealty the bordering rulers); each learns it by 'letter'. No scan
of all characters.
"""
from db import deeds, war_catalog
from db import death_engine as de

WRONGED_DEFENDER = 30.0
WRONGED_KIN = 15.0
GLAD_CLAIMANT = 20.0
GLAD_HATE = 5.0
HATE_OPINION = -40
BULLIED = 5.0
POINTS_PER_W = 30.0       # react moves opinion by round(30 * w)


def _rows(conn, q, p=None):
    res = conn.execute(q, p or {})
    out = []
    while res.has_next():
        out.append(res.get_next())
    return out


def _one(conn, q, p=None):
    r = _rows(conn, q, p)
    return r[0] if r else None


def deed_id_of(war_id):
    return f"deed_declared_war_{deeds.h(war_id)}"


WAR_EVENT_KINDS = {
    "war_battle": "battle",
    "war_siege": "siege",
    "war_fall": "fall_of_place",
    "war_assault": "storming",   # never the legacy crime kind `assault`
    "war_peace": "peace_made",
}


def event_deed_kind(kind):
    k = str(kind or "")
    if k in WAR_EVENT_KINDS:
        return WAR_EVENT_KINDS[k]
    if k.startswith("war_peace"):
        return "peace_made"
    if k.startswith("war_fall"):
        return "fall_of_place"
    return ""


def event_deed_id(war_id, kind, day_ord):
    dk = event_deed_kind(kind)
    if not dk or not war_id:
        return ""
    return f"deed_{dk}_{deeds.h(f'{war_id}|{kind}|{day_ord}')}"


def deed_for_event(war_id, kind, ev_id=""):
    """The deed id corresponding to a `war_event` node."""
    if not war_id:
        return ""
    k = str(kind or "")
    if k == "war_declared":
        return deed_id_of(war_id)
    dk = event_deed_kind(k)
    if not dk:
        return ""
    day_ord = ""
    if ev_id:
        parts = str(ev_id).rsplit("_", 1)
        if len(parts) == 2 and parts[1].lstrip("-").isdigit():
            day_ord = parts[1]
    return event_deed_id(war_id, k, day_ord) if day_ord != "" else ""


def _mark_ddl_if_ready(conn):
    """Avoid running DDL inside an open Kuzu transaction when the Deed schema
    is already present on `conn` (Kuzu Law 4)."""
    if not conn.__dict__.get("_sov_ddl_deeds"):
        if deeds.has_stance_cols(conn) and deeds.has_word_cols(conn):
            conn.__dict__["_sov_ddl_deeds"] = True


def _ruler_of_title(conn, tid):
    if not tid:
        return ""
    row = _one(conn, "MATCH (c:Character)-[:HOLDS_TITLE]->(t:TitleNode {id: $t}) "
                     "RETURN c.id ORDER BY c.id LIMIT 1", {"t": tid})
    return row[0] if row and row[0] else ""


def record_event(conn, war_or_id, kind, day_ord, text=""):
    """Mint the Deed row for a war event (`war_battle -> battle`,
    `war_siege -> siege`, `war_fall* -> fall_of_place`,
    `war_assault -> storming`, `war_peace* -> peace_made`). Safe inside an open
    Kuzu transaction. Returns the deed id, or None."""
    dk = event_deed_kind(kind)
    if not dk:
        return None
    if isinstance(war_or_id, dict):
        war_id = war_or_id.get("id") or ""
        atk_t = war_or_id.get("attacker_title") or war_or_id.get("atk") or ""
        def_t = war_or_id.get("defender_title") or war_or_id.get("def") or ""
    else:
        war_id = str(war_or_id or "")
        atk_t = def_t = ""
    if not war_id:
        return None
    if not atk_t or not def_t:
        w = _war(conn, war_id)
        if w:
            atk_t = atk_t or w["atk"]
            def_t = def_t or w["def"]
    atk = _ruler_of_title(conn, atk_t)
    dfn = _ruler_of_title(conn, def_t)
    _mark_ddl_if_ready(conn)
    did = event_deed_id(war_id, kind, day_ord)
    minute = int(day_ord or 0) * 1440 + 600
    did = deeds.record(
        conn, dk, atk, victim_id=dfn, deed_id=did, minute=minute,
        crime_key="", facts=[str(kind)], ref_id=war_id, text=text or "",
        teach_doers=False)
    if not did:
        return None
    for cid in (atk, dfn):
        if cid and not deeds._is_player(conn, cid):
            deeds.learn(conn, cid, did, "letter", minute, feel=False,
                        queue=False)
    return did


def _declarer(conn, ruler):
    """(who declared, in whose name): a child lord's war is declared by his REGENT in the child's
    name (regency_rule) - the deed's actor is the regent, so blame, memory and the stakes fall on
    the man who chose it, and the ward is named in the deed as its SUBJECT (what it is about). Everyone else
    declares for himself: (ruler, '')."""
    try:
        from db import regency_rule
        reg = regency_rule.rules(conn, ruler)
        if reg:
            return reg["regent_cid"], reg["ruler_cid"]
    except Exception as exc:
        print(f"[war_deeds] regency read skipped: {exc}")
    return ruler, ""


def ensure_declaration(conn, war_or_id, ctx=None):
    """Ensure the `declared_war` Deed row exists for `war_or_id` without
    teaching knowers yet; returns its deterministic deed id or None."""
    war_id = (war_or_id.get("id") if isinstance(war_or_id, dict)
              else str(war_or_id or ""))
    if not war_id:
        return None
    _mark_ddl_if_ready(conn)
    did = deed_id_of(war_id)
    if deeds.get(conn, did):
        return did
    w = _war(conn, war_id)
    if not w:
        return None
    atk = ctx.ruler_of(w["atk"]) if ctx is not None else _ruler_of_title(conn, w["atk"])
    dfn = ctx.ruler_of(w["def"]) if ctx is not None else _ruler_of_title(conn, w["def"])
    if not atk or not dfn or atk == dfn:
        return None
    ben = ([w["claimant"]] if w["claimant"]
           and w["claimant"] not in (atk, dfn) else [])
    actor, ward = _declarer(conn, atk)
    return deeds.record(
        conn, "declared_war", actor, victim_id=dfn,
        beneficiary_ids=ben, subject_ids=[ward] if ward else (),
        deed_id=did, crime_key="",
        facts=[w["cb"]], ref_id=war_id)


def _notify_player_deed(conn, pid, did, writer_cid, *, subjects=(),
                        kind="declared_war", minute=None):
    """Send the lord a real letter carrying `deed_ids=[did]` from `writer_cid`
    (he learns on reading via post_api.read_letter), or fall back to
    `word.send_word` with the steward as bearer when no writer exists."""
    if not pid or not did or deeds.via_of(conn, pid, did):
        return None
    from db import post_engine as pe
    try:
        for l in pe.all_letters(conn):
            if l.get("recipient_cid") == pid and did in (l.get("deed_ids") or []):
                return l.get("id")
    except Exception:
        pass
    body = " ".join(pe.made_known_lines(conn, {"deed_ids": [did]}, pid))
    if not body:
        body = (deeds.get(conn, did) or {}).get("text") or kind
    if writer_cid and writer_cid != pid:
        try:
            lid = pe.create_letter(conn, writer_cid, pid, body, intent="news",
                                   signed=True, origin="instrument")
            if lid:
                letter = pe.load_letter(conn, lid)
                if letter:
                    letter["deed_ids"] = [did]
                    letter["narration"] = True
                    pe.save_letter(conn, {**letter, "id": lid})
                    return lid
        except Exception as exc:
            print(f"[war_deeds] letter for {did} skipped: {exc}")
    try:
        from db import word
        seat = word.seat_of(conn, pid) or ""
        stw = word.steward_of(conn, seat) if seat else None
        return word.send_word(
            conn,
            facts=[body],
            subjects=[s for s in subjects if s and s != pid],
            origin_id=seat,
            scope=word.HOUSEHOLD,
            kind=kind,
            bearer=stw,
            at_minute=minute,
            deed_id=did,
        )
    except Exception as exc:
        print(f"[war_deeds] word for {did} skipped: {exc}")
        return None


def learn_summons(conn, war_or_id, cid, day_ord=0, sender="", ctx=None):
    """Ensure `declared_war` exists for `war_or_id` and teach it to `cid` via
    `'letter'` when a summons / declaration instrument reaches their realm.
    When `cid` is the player, send a real letter carrying `deed_ids` (learned on
    reading) or fall back to `word.send_word` with the steward as bearer."""
    if not cid:
        return None
    war_id = (war_or_id.get("id") if isinstance(war_or_id, dict)
              else str(war_or_id or ""))
    if not war_id:
        return None
    did = ensure_declaration(conn, war_or_id, ctx=ctx)
    if not did:
        return None
    minute = int(day_ord) * 1440 + 600 if day_ord else deeds._now(conn)
    if deeds._is_player(conn, cid):
        w = _war(conn, war_id)
        atk = (ctx.ruler_of(w["atk"]) if (ctx is not None and w)
               else (_ruler_of_title(conn, w["atk"]) if w else ""))
        dfn = (ctx.ruler_of(w["def"]) if (ctx is not None and w)
               else (_ruler_of_title(conn, w["def"]) if w else ""))
        writer = sender or atk
        _notify_player_deed(conn, cid, did, writer,
                            subjects=(writer, atk, dfn),
                            kind="declared_war", minute=minute)
        return did
    deeds.learn(conn, cid, did, "letter", minute, source=sender or "")
    return did


def knows_war(conn, cid, war_id) -> bool:
    """True when `cid` has a KNOWS_DEED edge to `deed_id_of(war_id)` OR to any
    deed whose `ref_id == war_id`."""
    if not cid or not war_id:
        return False
    did = deed_id_of(war_id)
    return bool(_one(
        conn,
        "MATCH (c:Character {id: $c})-[:KNOWS_DEED]->(d:Deed) "
        "WHERE d.id = $d OR d.ref_id = $w RETURN d.id ORDER BY d.id LIMIT 1",
        {"c": cid, "d": did, "w": war_id}))


def player_heard_event(conn, pid, war_id, kind, did) -> bool:
    """Whether `pid` already knows the war deed `did` for `news_for_player`.
    For `war_declared`, if `pid` only holds the `letter` edge from a summons
    instrument whose seal has not been broken yet, let `news_for_player` still
    hand the herald's word to `word.send_word`."""
    if not pid or not did:
        return False
    via = deeds.via_of(conn, pid, did)
    if not via:
        return False
    if kind == "war_declared" and via == "letter" and war_id:
        try:
            import json
            from db import diplomacy
            row = _one(conn, "MATCH (w:WarNode {id: $id}) RETURN w.detail",
                       {"id": war_id})
            det = json.loads(row[0] or "{}") if row and row[0] else {}
            s_lid = (det.get("summons") or {}).get("letter") or ""
            if s_lid and not diplomacy.letter_known(conn, s_lid):
                return False
        except Exception:
            pass
    return True


def _war(conn, war_id):
    row = _one(conn, "MATCH (w:WarNode {id: $id}) RETURN w.cb, "
                     "w.attacker_title, w.defender_title, w.goal_title, "
                     "w.claimant_cid, w.started_day", {"id": war_id})
    if not row:
        return None
    return {"id": war_id, "cb": row[0] or "", "atk": row[1] or "",
            "def": row[2] or "", "goal": row[3] or "",
            "claimant": row[4] or "", "day": int(row[5] or 0)}


def _alive_of(conn, ids):
    ids = sorted({i for i in ids if i})
    if not ids:
        return set()
    return {r[0] for r in _rows(
        conn, f"MATCH (c:Character) WHERE c.id IN $ids AND {de.alive('c')} "
              f"RETURN c.id", {"ids": ids})}


def _claimants(conn, goal, day):
    """Living souls holding an unexpired CLAIM_ON the goal title."""
    if not goal:
        return set()
    out = set()
    try:
        for cid, exp in _rows(
                conn, f"MATCH (c:Character)-[cl:CLAIM_ON]->(t:TitleNode "
                      f"{{id: $t}}) WHERE {de.alive('c')} "
                      f"RETURN c.id, cl.expires_day", {"t": goal}):
            if exp and int(exp) < day:
                continue
            out.add(cid)
    except Exception:
        pass
    return out


def _kin_ids(conn, cid):
    from db.household_generator import close_kin_set
    kin = set(close_kin_set(conn, cid))
    kin |= {r[0] for r in _rows(
        conn, "MATCH (x:Character {id: $a})-[:MARRIED_TO]-(y:Character) "
              "RETURN DISTINCT y.id", {"a": cid})}
    return kin


def _haters(conn, dfn):
    """Souls with a quarrel against the defender ruler: IS_RIVAL either way,
    or an opinion of him at or below HATE_OPINION."""
    out = {r[0] for r in _rows(
        conn, "MATCH (x:Character {id: $a})-[:IS_RIVAL]-(y:Character) "
              "RETURN DISTINCT y.id", {"a": dfn})}
    out |= {r[0] for r in _rows(
        conn, "MATCH (a:Character)-[o:OPINION_OF]->(b:Character {id: $b}) "
              "WHERE o.score <= $t RETURN DISTINCT a.id",
        {"b": dfn, "t": HATE_OPINION})}
    return out


def _bordering_rulers(conn, ctx, war):
    """Living rulers whose county touches a county of the defender's realm,
    the two belligerent realms themselves left out."""
    ours = ctx.counties(war["def"])
    if not ours:
        return set()
    locs = [loc for _t, loc in ours]
    by_loc = {loc: t for t, loc in ctx._county_loc.items()}
    skip = set(ctx.members(war["def"])) | set(ctx.members(war["atk"]))
    out = set()
    for _x, y in _rows(
            conn, "MATCH (x:LocationNode)-[:BORDERS]-(y:LocationNode) "
                  "WHERE x.id IN $a RETURN x.id, y.id", {"a": locs}):
        t = by_loc.get(y)
        if not t or t in skip:
            continue
        r = ctx.ruler_of(t)
        if r:
            out.add(r)
    return out


def knowers_of(conn, ctx, war, atk, dfn):
    """The bounded set that hears of the declaration."""
    cand = {dfn}
    cand |= _kin_ids(conn, dfn)
    cand |= _claimants(conn, war["goal"], war["day"])
    if war["claimant"]:
        cand.add(war["claimant"])
    rulers = set(ctx._ruler.values())
    cand |= (_haters(conn, dfn) & rulers)
    if war["cb"] == "cb_demand_fealty":
        cand |= _bordering_rulers(conn, ctx, war)
    cand.discard(atk)
    cand.discard("")
    return sorted(_alive_of(conn, cand))


def record_declaration(conn, ctx, war_id):
    """Record the declared_war deed (replay-safe id) and let its bounded set
    of knowers hear of it by letter. Called once from war_engine._declare_war,
    after the WarNode is written. Returns the deed id, or None."""
    war = _war(conn, war_id)
    if not war:
        return None
    atk, dfn = ctx.ruler_of(war["atk"]), ctx.ruler_of(war["def"])
    if not atk or not dfn or atk == dfn:
        return None
    ben = []
    if war["claimant"] and war["claimant"] not in (atk, dfn):
        ben.append(war["claimant"])
    _mark_ddl_if_ready(conn)
    actor, ward = _declarer(conn, atk)
    did = deeds.record(
        conn, "declared_war", actor, victim_id=dfn, beneficiary_ids=ben,
        subject_ids=[ward] if ward else (),
        deed_id=deed_id_of(war_id), crime_key="",
        facts=[war["cb"]], ref_id=war_id)
    if not did:
        return None
    minute = deeds._now(conn)
    for cid in knowers_of(conn, ctx, war, atk, dfn):
        if deeds._is_player(conn, cid):
            _notify_player_deed(conn, cid, did, atk,
                                subjects=(atk, dfn, war["claimant"]),
                                kind="declared_war", minute=minute)
            continue
        deeds.learn(conn, cid, did, "letter", minute)
    return did


# ----------------------------------------------------------------- the stake

def vengeful_factor(conn, cid):
    """0.5 (forbearing) .. 1.5 (unforgiving) from the soul's vengefulness."""
    try:
        from db import temperament
        v = int(temperament.values_of(conn, cid).get("vengefulness") or 0)
    except Exception:
        v = 0
    return 0.5 + (max(-100, min(100, v)) + 100) / 200.0


def _excommunicated(conn, cid):
    try:
        row = _one(conn, "MATCH (c:Character {id: $c}) "
                         "RETURN coalesce(c.excommunicated, false)", {"c": cid})
        return bool(row and row[0])
    except Exception:
        return False


def stake(conn, knower, deed, inv):
    """(kind, signed w) of `knower` toward a declared_war deed; see the
    module header's table. Called by deeds.stake_of for statecraft kinds."""
    doers = [c for c, r in inv if r in ("actor", "partner")]
    if knower in doers:
        return "doer", 0.0
    war = _war(conn, deed.get("ref_id") or "")
    dfn = deed.get("victim_id") or ""
    if not war or not dfn:
        return "none", 0.0
    scale = war_catalog.justice_scale(
        war["cb"], war["cb"] == "cb_holy_war" and _excommunicated(conn, dfn))
    cands = []                                   # (kind, scaled points)
    if knower == dfn:
        cands.append(("defender", -WRONGED_DEFENDER
                      * vengeful_factor(conn, knower) * scale))
    elif deeds._kin(conn, knower, dfn):
        cands.append(("kin", -WRONGED_KIN * scale))
    if (any(c == knower and r == "beneficiary" for c, r in inv)
            or knower == war["claimant"]
            or knower in _claimants(conn, war["goal"], war["day"])):
        cands.append(("claimant", GLAD_CLAIMANT * scale))
    if knower != dfn:
        hate = 0.0
        if deeds._rivals(conn, knower, dfn):
            hate += GLAD_HATE
        if deeds._score(conn, knower, dfn, "OPINION_OF") <= HATE_OPINION:
            hate += GLAD_HATE
        if hate:
            cands.append(("hater", hate * scale))
    if war["cb"] == "cb_demand_fealty" and knower != dfn:
        cands.append(("bullied", -BULLIED))
    if not cands:
        return "none", 0.0
    kind, pts = max(cands, key=lambda t: (abs(t[1]), t[0]))
    return kind, pts / POINTS_PER_W
