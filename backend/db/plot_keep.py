"""Keep plot core (Epic C Phase C2 Part 1): motives, moral gates, jobs, word bands, offers, begin/support/abandon."""
from __future__ import annotations

import datetime
import json
import re

from db import ages, deeds, door_locks, finance_engine, lieges, officer_missions, outfit_store, plots, skills, temperament
from db import drama_engine as de
from db import household_generator as hg
from db import household_roles as hr

_rows, _one = hr._rows, hr._one

C2_KINDS: dict[str, tuple[str, ...]] = {"undermine": ("council", "dues", "slander"), "kill": ("poison", "blade")}
RIPE_DAYS_KEEP: int = plots.DEFAULT_RIPE_DAYS_KEEP
COUNCIL_BLOC_DAYS: int = 60
WITHHELD_DUES_DAYS: int = 90

FOOD_ACCESS_ROLES: frozenset[str] = frozenset({
    "cook", "under_cook", "kitchen_boy", "butler", "pantler", "baker",
    "brewer", "hall_servant", "page", "handmaid", "chambermaid", "lady_in_waiting",
})
CHAMBER_KEY_ROLES: frozenset[str] = frozenset({"steward", "seneschal", "chamberlain", "marshal", "guard_sergeant", "guard", "porter", "gaoler"})
BLADE_ROLES: frozenset[str] = frozenset({"marshal", "knight", "guard_sergeant", "guard", "man_at_arms", "squire", "watchman", "huntsman"})
JOB_TAGS: tuple[str, ...] = ("food", "key", "lockpick", "blade", "voice", "payer", "hand")

ODDS_BANDS: tuple[str, ...] = ("hopeless", "slim", "uncertain", "fair", "strong", "near-certain")
RISK_BANDS: tuple[str, ...] = ("well-kept", "guarded", "fraying", "perilous", "all-but-open")
RIPENESS_WORDS: tuple[str, ...] = ("newly laid", "gathering", "nearly ripe", "ripe to strike")
SUPPORTER_COUNT_WORDS: tuple[str, ...] = ("no quiet backers yet", "one quiet backer", "a few quiet backers", "many quiet backers")

_ODDS_CUTS, _RISK_CUTS = (20, 35, 50, 68, 85), (18, 35, 55, 75)
_DARK_KILL_TRAITS = frozenset({"Ambitious", "Deceitful", "Vengeful", "Sadistic", "Callous", "Murderer", "Schemer", "Arbitrary", "Kinslayer"})
_KEY_JOBS_BY_AIM = {"poison": frozenset({"food"}), "blade": frozenset({"blade", "key", "lockpick"}), "council": frozenset({"voice"}), "dues": frozenset({"payer"}), "slander": frozenset({"voice"})}
_MISSING_NEED_WORDS = {
    "poison": "needs someone near the cup or kitchen",
    "council": "needs a voice on the council",
    "dues": "needs a vassal or waged hand under the mark",
}
_KILL_BAN_RE = re.compile(r"\b(kill|killing|murder|bloodshed|shed\s+blood|take\s+a\s+life|slay|assassinat|poison)\b", re.IGNORECASE)

def _band_idx(val: int | float, cuts: tuple[int, ...]) -> int:
    return sum(1 for c in cuts if val >= c)

def _supporter_word(n: int) -> str:
    return SUPPORTER_COUNT_WORDS[0 if n <= 0 else (1 if n == 1 else (2 if n <= 3 else 3))]

def _detail_of(plot: dict | None) -> dict:
    if not isinstance(plot, dict):
        return {}
    if isinstance(plot.get("detail_obj"), dict):
        return plot["detail_obj"]
    raw = plot.get("detail")
    if isinstance(raw, str) and raw.strip():
        try:
            d = json.loads(raw)
            return d if isinstance(d, dict) else {}
        except ValueError:
            return {}
    return {}

def _role_keys(roles) -> set[str]:
    out: set[str] = set()
    rk = hg.role_key_of(roles)
    if rk:
        out.add(rk)
    for r in roles or ():
        s = str(r).strip().lower().replace("-", "_").replace(" ", "_")
        if s:
            out.add(s)
    if "household_knight" in out:
        out.add("knight")
    return out

def _post_of(roles) -> str:
    rk = hg.role_key_of(roles)
    if rk and rk in hg.ROLE_CATALOG:
        return str(hg.ROLE_CATALOG[rk].get("title") or rk.replace("_", " ")).lower()
    for r in roles or ():
        s = str(r).strip()
        if s and not s.startswith("[") and s != "Player":
            return s.lower()
    return "courtier"

def _edge_val(conn, a: str, b: str, rel: str) -> int:
    if not a or not b:
        return 0
    row = _one(conn, f"MATCH (:Character {{id: $a}})-[r:{rel}]->(:Character {{id: $b}}) RETURN coalesce(r.score, 0) ORDER BY r.score DESC LIMIT 1", {"a": a, "b": b})
    return int(row[0] or 0) if row else 0

def _marriage_motive_holds(conn, cid: str, spouse: str, traits: set, gains: bool) -> bool:
    """Marriage under strain P3: a hated spouse is a 'marriage' poison motive only where the plotter has NO way
    out. When a divorce road is OPEN to him (his faith's door would grant it now - marriage_strain.road_open) he
    divorces instead and the motive is dropped, unless he is Ambitious / Callous (HARD_TRAITS) or stands to gain
    by the death (`gains`: the spouse is a succession target of his). Where the road is shut (a Catholic who
    cannot pay the church) it stays. Never raises: a failed read keeps the old motive."""
    try:
        from db import marriage_strain as ms
        if gains or traits & set(ms.HARD_TRAITS):
            return True
        return not ms.road_open(conn, cid, spouse)
    except Exception as exc:
        print(f"[plot_keep] marriage motive road read skipped: {exc}")
        return True

def _char_sheet(conn, cid: str):
    if conn is None or not cid:
        return None
    return _one(conn, "MATCH (c:Character {id: $id}) RETURN c.roles, c.visible_traits, c.hidden_traits, coalesce(c.council_of, ''), coalesce(c.serves_cid, ''), coalesce(c.military_strength, 0)", {"id": cid})

def gaoled_ids(conn, ids, today_ord: int | None = None) -> set[str]:
    """Of `ids`, those held: a celled/seated prisoner OR a live gaol sentence (house arrest stays free to plot)."""
    ids = sorted({str(i) for i in (ids or ()) if i})
    if conn is None or not ids:
        return set()
    try:
        from db import dungeon as _dg_pk
        out = {str(c) for c in (_dg_pk.celled_cids(conn) or ()) if str(c) in ids}
    except Exception:
        out = {str(r[0]) for r in _rows(conn, "MATCH (c:Character)-[:PRISONER_OF]->(:TitleNode) WHERE c.id IN $ids RETURN DISTINCT c.id ORDER BY c.id ASC", {"ids": ids})}
    if outfit_store.has_column(conn, "Character", "gaoled_until_day"):
        d = int(today_ord if today_ord is not None else hr._game_date(conn).toordinal())
        out |= {str(r[0]) for r in _rows(conn, "MATCH (c:Character) WHERE c.id IN $ids AND coalesce(c.gaoled_until_day, 0) > $d RETURN c.id ORDER BY c.id ASC", {"ids": ids, "d": d})}
    return out

def _is_married(conn, a: str, b: str) -> bool:
    return bool(a and b and a != b and _one(conn, "MATCH (c:Character {id: $c})-[:MARRIED_TO]-(:Character {id: $t}) RETURN c.id ORDER BY c.id ASC LIMIT 1", {"c": a, "t": b}))

def is_c2_plot(plot: dict | None) -> bool:
    return bool(_detail_of(plot).get("c2_plot"))

def begun_deed_id(plot_id: str) -> str:
    pid = str(plot_id or "").strip()
    return f"deed_plot_begun_{pid}" if pid else ""

_UNSET = object()


def has_food_access(conn, cid: str, target_id: str, fort_id: str = "", *,
                    res_ids: set[str] | None = None,
                    cid_row: tuple | None = None,
                    spouses: set[str] | None = None) -> bool:
    if conn is None or not cid or not target_id or cid == target_id:
        return False
    row = cid_row if cid_row is not None else _one(conn, "MATCH (c:Character {id: $id}) RETURN coalesce(c.is_dead, false), c.roles", {"id": cid})
    if not row or bool(row[0]):
        return False
    rids = res_ids if res_ids is not None else (hr._fort_resident_ids(conn, fort_id) if fort_id else set())
    if fort_id and cid not in rids and hr.fort_of(conn, cid) != fort_id:
        return False
    if _role_keys(row[1]) & FOOD_ACCESS_ROLES:
        return True
    if (target_id in spouses) if spouses is not None else _is_married(conn, cid, target_id):
        if fort_id:
            if target_id in rids or hr.fort_of(conn, target_id) == fort_id:
                return True
        else:
            cf, tf = hr.fort_of(conn, cid), hr.fort_of(conn, target_id)
            if not cf or cf == tf:
                return True
    if _same_house_bond(conn, cid, target_id):
        # a co-wife or a concubine of the same man / woman (jealousy J2): she eats at the same table
        if fort_id:
            if target_id in rids or hr.fort_of(conn, target_id) == fort_id:
                return True
        else:
            cf, tf = hr.fort_of(conn, cid), hr.fort_of(conn, target_id)
            if not cf or cf == tf:
                return True
    return bool(_one(conn, "MATCH (:Character {id: $c})-[:SLEEPS_AT]->(l:LocationNode)<-[:SLEEPS_AT]-(:Character {id: $t}) RETURN l.id ORDER BY l.id ASC LIMIT 1", {"c": cid, "t": target_id}))

def _same_house_bond(conn, a: str, b: str) -> bool:
    """Are a and b bound to ONE person (co-wives, a wife and a concubine, two concubines), or is one the
    other's concubine? Plural unions are lawful (P0); the bond puts them in one household."""
    try:
        from db import religion_mechanics as rm
        def ties(c):
            t = set(rm.spouses_of(conn, c)) | set(rm.concubines_of(conn, c))
            p = rm.patron_of(conn, c)
            if p:
                t.add(p)
            return t
        ta, tb = ties(a), ties(b)
        if b in ta or a in tb:
            return True
        return bool((ta & tb) - {a, b})
    except Exception as exc:
        print(f"[plot_keep] house bond read skipped: {exc}")
        return False

def _has_chamber_access(conn, cid: str, target_id: str) -> bool:
    if not cid or not target_id or cid == target_id:
        return False
    if _is_married(conn, cid, target_id):
        return True
    for (rid,) in _rows(conn, "MATCH (:Character {id: $t})-[:SLEEPS_AT]->(l:LocationNode) RETURN l.id ORDER BY l.id ASC", {"t": target_id}):
        if cid in ((door_locks._room_row(conn, rid) or {}).get("blob", {}).get("owner_cids") or ()):
            return True
    return False

def _is_payer_of(conn, cid: str, target_id: str, roles, council_of: str, serves_cid: str, court_id: str, *, ruler=_UNSET) -> bool:
    if not cid or not target_id or cid == target_id:
        return False
    if council_of == target_id or serves_cid == target_id:
        return True
    if lieges.liege_of(conn, cid) == target_id:
        return True
    if court_id and (hr.lord_of_keep(conn, court_id) if ruler is _UNSET else ruler) == target_id:
        return bool(_role_keys(roles) & (hr.OFFICER_ROLE_KEYS | FOOD_ACCESS_ROLES | CHAMBER_KEY_ROLES | BLADE_ROLES))
    return False

def job_for_member(conn, cid: str, plot: dict) -> str:
    if conn is None or not cid or not isinstance(plot, dict):
        return "hand"
    aim, target_id, court_id = str(plot.get("aim") or ""), str(plot.get("target_id") or ""), str(plot.get("court_id") or "")
    row = _char_sheet(conn, cid)
    if not row:
        return "hand"
    roles, vis, hid, council_of, serves_cid, mil = row
    rks, traits = _role_keys(roles), set(vis or ()) | set(hid or ())
    if aim == "poison":
        return "food" if has_food_access(conn, cid, target_id, court_id) else "hand"
    if aim == "blade":
        if (rks & CHAMBER_KEY_ROLES) or _has_chamber_access(conn, cid, target_id):
            return "key"
        if int(skills.skill_of(conn, cid, "intrigue") or 0) >= 9 or "Deceitful" in traits:
            return "lockpick"
        return "blade" if ((rks & BLADE_ROLES) or int(mil or 0) >= 8) else "hand"
    if aim == "council":
        return "voice" if bool(council_of) else "hand"
    if aim == "dues":
        return "payer" if _is_payer_of(conn, cid, target_id, roles, str(council_of or ""), str(serves_cid or ""), court_id) else "hand"
    if aim == "slander":
        hall_rks = {"courtier", "companion", "jester", "musician", "courier"} | FOOD_ACCESS_ROLES
        return "voice" if (({"Gregarious", "Deceitful"} & traits) or bool(council_of) or bool(rks & hall_rks)) else "hand"
    return "hand"

def _spymaster_risk_adj(conn, court_id: str, member_cids: set[str]) -> int:
    ruler = hr.lord_of_keep(conn, court_id) if (conn is not None and court_id) else ""
    spy = officer_missions.seat_holder(conn, ruler, "spymaster") if ruler else ""
    if not spy:
        return 0
    if spy in member_cids:
        return -10
    # at home = on his standing duty OR sweeping this very court (C3): a sweep never lowers the watch
    return 12 if (officer_missions.at_home_watching(finance_engine._load_state(conn) or {}, spy) and spy not in gaoled_ids(conn, [spy])) else 0

def strength_from_stats(plot: dict, members: list[dict], intrigue: int, military: int) -> int:
    """Pure: plot strength from the leader's pre-fetched intrigue and military_strength (no queries)."""
    aim = str((plot or {}).get("aim") or "")
    key_jobs = _KEY_JOBS_BY_AIM.get(aim, frozenset())
    recruits = [m for m in (members or ()) if m.get("role") == "recruit"]
    raw_str = int(intrigue or 0) * 3 + (int(military or 0) * 2 if aim == "blade" else 0)
    raw_str += sum(12 + (18 if str(m.get("job") or "") in key_jobs else 0) for m in recruits) + 7 * sum(1 for m in (members or ()) if m.get("role") == "supporter")
    return max(0, min(100, int(raw_str)))

def compute_strength_and_risk(conn, plot: dict, members: list[dict]) -> dict:
    p = plot or {}
    aim, leader_id, court_id = str(p.get("aim") or ""), str(p.get("leader_id") or ""), str(p.get("court_id") or "")
    depose_strength = None
    if p.get("kind") == "depose" and p.get("id") and conn is not None:
        # C8: one door - a depose plot's strength is plot_depose's (the guard rides in it); the rest (words, risk) as any plot
        from db import plot_depose
        depose_strength = plot_depose.recompute_strength(conn, str(p["id"]))[0]
    mem_list = list(members or ()) or (plots.members_of(conn, str(p["id"])) if (p.get("id") and conn is not None) else [])
    recruits = [m for m in mem_list if m.get("role") == "recruit"]
    supporters = [m for m in mem_list if m.get("role") == "supporter"]
    key_jobs = _KEY_JOBS_BY_AIM.get(aim, frozenset())
    intrigue = int(skills.skill_of(conn, leader_id, "intrigue") or 0) if (conn is not None and leader_id) else 0
    mrow = _one(conn, "MATCH (c:Character {id: $id}) RETURN coalesce(c.military_strength, 0)", {"id": leader_id}) if (aim == "blade" and conn is not None and leader_id) else None
    strength = strength_from_stats(p, mem_list, intrigue, int(mrow[0] or 0) if mrow else 0)
    if depose_strength is not None:
        strength = min(100, depose_strength)
    inner_jobs: set[str] = set()
    for m in mem_list:
        if m.get("role") in ("leader", "recruit"):
            jb = str(m.get("job") or "") or (job_for_member(conn, str(m["cid"]), p) if (conn is not None and m.get("cid")) else "")
            if jb:
                inner_jobs.add(jb)
    if not inner_jobs and conn is not None and leader_id:
        inner_jobs.add(job_for_member(conn, leader_id, p))
    missing_need = _MISSING_NEED_WORDS[aim] if (aim in _MISSING_NEED_WORDS and not (inner_jobs & key_jobs)) else ""
    odds_idx = min(_band_idx(strength, _ODDS_CUTS), 1) if missing_need else _band_idx(strength, _ODDS_CUTS)
    secrecy = int(p["secrecy"] if p.get("secrecy") is not None else plots.DEFAULT_SECRECY)
    member_cids = {str(m["cid"]) for m in mem_list if m.get("cid")} | ({leader_id} if leader_id else set())
    guard_pen = 0
    if conn is not None and member_cids:
        try:
            from db import dungeon as _dg_pr
            _hs = set(_dg_pr.house_arrest_cids(conn) or ()) & member_cids
            if any(_dg_pr.is_guarded(conn, c) for c in _hs):
                guard_pen = 15
        except Exception:
            pass
    exp_risk = max(0, min(100, (100 - secrecy) + 6 * len(recruits) + 9 * len(supporters) + _spymaster_risk_adj(conn, court_id, member_cids) + guard_pen))
    return {
        "strength": strength, "odds_word": ODDS_BANDS[odds_idx], "risk_word": RISK_BANDS[_band_idx(exp_risk, _RISK_CUTS)],
        "supporter_count_word": _supporter_word(len(supporters)), "missing_need": missing_need,
    }

def _has_claim_table(conn) -> bool:
    d = getattr(conn, "__dict__", None)
    gen = None
    try:
        import kuzu_stmt_cache as _ksc
        if _ksc._installed[0]:
            gen = _ksc._gen[0]
    except Exception:
        gen = None
    if gen is not None and isinstance(d, dict):
        hit = d.get("_sov_pk_claim_tbl")
        if hit is not None and hit[0] == gen:
            return hit[1]
    has = "CLAIM_ON" in {str(r[0]) for r in _rows(conn, "CALL show_tables() RETURN name")}
    if gen is not None and isinstance(d, dict):
        d["_sov_pk_claim_tbl"] = (gen, has)
    return has

def _succession_targets_for(conn, cid: str, today: datetime.date, ctx: dict, *, spouses: set[str] | None = None) -> set[str]:
    targets: set[str] = set()
    own_kids = set(hr._children_of(conn, cid))
    bens = sorted({cid} | own_kids | (spouses if spouses is not None else set(hr._spouses_of(conn, cid))))
    heir_rows = _rows(conn, "MATCH (b:Character)-[r:HEIR_TO]->(t:TitleNode) WHERE b.id IN $bens RETURN b.id, t.id, coalesce(r.line_of_succession, 99) ORDER BY t.id ASC, b.id ASC", {"bens": bens})
    if heir_rows:
        tids = sorted({str(r[1]) for r in heir_rows})
        holders: dict[str, set[str]] = {}
        for t, h in _rows(conn, "MATCH (h:Character)-[:HOLDS_TITLE]->(t:TitleNode) WHERE t.id IN $tids AND coalesce(h.is_dead, false) = false RETURN t.id, h.id ORDER BY t.id ASC, h.id ASC", {"tids": tids}):
            holders.setdefault(str(t), set()).add(str(h))
        ahead_by_t: dict[str, list[tuple[int, str]]] = {}
        for tid, aid, pos in _rows(conn, "MATCH (a:Character)-[ra:HEIR_TO]->(t:TitleNode) WHERE t.id IN $tids AND coalesce(a.is_dead, false) = false RETURN t.id, a.id, coalesce(ra.line_of_succession, 99) ORDER BY t.id ASC, a.id ASC", {"tids": tids}):
            ahead_by_t.setdefault(str(tid), []).append((int(pos or 99), str(aid)))
        for b_id, tid, pos in heir_rows:
            b_s, t_s, p_i = str(b_id), str(tid), int(pos or 99)
            t_holders = holders.get(t_s, set())
            if b_s in t_holders:
                continue
            for holder in t_holders:
                if holder and holder != cid and not (b_s != cid and holder in own_kids):
                    targets.add(holder)
            for apos, aid in ahead_by_t.get(t_s, ()):
                if apos < p_i and aid != cid and aid != b_s and not (b_s != cid and aid in own_kids):
                    targets.add(aid)
    if _has_claim_table(conn):
        q_cl = "MATCH (b:Character)-[cl:CLAIM_ON]->(:TitleNode)<-[:HOLDS_TITLE]-(h:Character) WHERE b.id IN $bens AND coalesce(h.is_dead, false) = false AND (coalesce(cl.expires_day, 0) = 0 OR cl.expires_day >= $d) RETURN DISTINCT b.id, h.id ORDER BY b.id ASC, h.id ASC"
        for b_id, h_id in _rows(conn, q_cl, {"bens": bens, "d": int(today.toordinal())}):
            if str(h_id) != str(b_id) and str(h_id) != cid:
                targets.add(str(h_id))
    for key in ("heir_lines", "claim_lines"):
        for item in ctx.get(key) or ():
            if isinstance(item, dict):
                hc = str(item.get("holder_cid") or "")
                if hc and hc != cid:
                    targets.add(hc)
                for ah in item.get("ahead") or ():
                    ac = str(ah.get("cid") or "") if isinstance(ah, dict) else ""
                    if ac and ac != cid:
                        targets.add(ac)
    return targets

def _grudge_ids_from_ctx(ctx: dict, player_id: str) -> set[str]:
    out: set[str] = set()
    g = ctx.get("grudge")
    for it in (g if isinstance(g, (list, tuple, set)) else ((g,) if g else ())):
        if isinstance(it, dict) and it.get("cid"):
            out.add(str(it["cid"]))
        elif isinstance(it, str) and it:
            out.add(it)
    if player_id and ctx.get("player_grudge"):
        out.add(player_id)
    return out

def candidate_targets_for(conn, fort_id: str, cid: str, ctx: dict | None, player_id: str = "") -> list[dict]:
    if conn is None or not cid:
        return []
    ctx_d = ctx if isinstance(ctx, dict) else {}
    pid = str(player_id or "") or str(lieges.player_id(conn) or "")
    if cid == pid or ctx_d.get("held"):
        return []
    today = hr._game_date(conn)
    if gaoled_ids(conn, [cid], int(today.toordinal())):
        return []
    me = _one(conn, "MATCH (c:Character {id: $id}) RETURN c.dob, coalesce(c.is_dead, false), c.roles, c.visible_traits, c.hidden_traits, coalesce(c.soul, ''), coalesce(c.council_of, ''), coalesce(c.serves_cid, ''), coalesce(c.military_strength, 0)", {"id": cid})
    if not me or bool(me[1]) or "Player" in (me[2] or ()):
        return []
    my_age = hr._age_on(me[0], today)
    if my_age is None or my_age < ages.ADULT_AGE or plots.plots_of(conn, cid, roles=("leader",), active_only=True):
        return []
    res_ids = set(hr._fort_resident_ids(conn, fort_id)) if fort_id else set()
    pool_ids = set(res_ids)
    if pid and fort_id and (pid in pool_ids or hr.fort_of(conn, pid) == fort_id):
        pool_ids.add(pid)
    for key in ("co_present", "people"):
        for p in ctx_d.get(key) or ():
            pc = str(p.get("cid") or "") if isinstance(p, dict) else ""
            if pc and (not fort_id or pc in pool_ids or hr.fort_of(conn, pc) == fort_id):
                pool_ids.add(pc)
    pool_ids.discard(cid)
    if not pool_ids:
        return []
    pool_list = sorted(pool_ids)
    c_rows = _rows(conn, "MATCH (c:Character) WHERE c.id IN $ids AND coalesce(c.is_dead, false) = false RETURN c.id, c.name, c.dob, c.roles, coalesce(c.council_of, '') ORDER BY c.id ASC", {"ids": pool_list})
    if not c_rows:
        return []
    op_map = {str(t): int(sc or 0) for t, sc in _rows(conn, "MATCH (:Character {id: $a})-[r:OPINION_OF]->(b:Character) WHERE b.id IN $ids RETURN b.id, coalesce(r.score, 0)", {"a": cid, "ids": pool_list})}
    admired, envied = {str(x) for x in (ctx_d.get("admired") or ())}, set()
    for tid, rep, adm in _rows(conn, "MATCH (:Character {id: $a})-[e:ESTEEM_OF]->(b:Character) WHERE b.id IN $ids RETURN b.id, coalesce(e.reproach, false), coalesce(e.admires, false)", {"a": cid, "ids": pool_list}):
        if bool(adm):
            admired.add(str(tid))
        elif bool(rep):
            envied.add(str(tid))
    spouses = set(hr._spouses_of(conn, cid))
    lover_spouses = {str(r[0]) for r in _rows(conn, "MATCH (:Character {id: $a})-[:IS_LOVER]-(lv:Character)-[:MARRIED_TO]-(sp:Character) WHERE coalesce(lv.is_dead, false) = false AND coalesce(sp.is_dead, false) = false RETURN DISTINCT sp.id", {"a": cid})}
    rivals = {str(r[0]) for r in _rows(conn, "MATCH (:Character {id: $a})-[:IS_RIVAL]-(b:Character) WHERE b.id IN $ids RETURN DISTINCT b.id", {"a": cid, "ids": pool_list})}
    grudge_ids = _grudge_ids_from_ctx(ctx_d, pid) | rivals
    succ_ids = _succession_targets_for(conn, cid, today, ctx_d, spouses=spouses)
    traits = set(me[3] or ()) | set(me[4] or ())
    me_sheet = (me[2], me[3], me[4], me[6], me[7], me[8])
    me_food_row = (bool(me[1]), me[2])
    vals = temperament.values_of(conn, cid)
    compassion, honour = int(vals.get("compassion", 0)), int(vals.get("honour", 0))
    nw_items = list(ctx_d.get("never_would") or ())
    if not nw_items and me[5]:
        try:
            nw_items = list((json.loads(str(me[5])) or {}).get("never_would") or ())
        except ValueError:
            nw_items = []
    forbid_kill, ambitious = any(_KILL_BAN_RE.search(str(x)) for x in nw_items), "Ambitious" in traits
    # JEALOUSY J2: whom a consumed soul may name - a rival, or a partner whose love has curdled (the OPEN
    # target rule lives in jealousy_heat.plot_targets); only the people in the keep's pool can be reached.
    try:
        from db import jealousy_heat
        jeal = jealousy_heat.plot_targets(conn, cid, traits)
    except Exception as exc:
        print(f"[plot_keep] jealousy targets skipped: {exc}")
        jeal = {}
    intrigue, ruler = _UNSET, _UNSET
    out: list[tuple[int, str, dict]] = []
    for tid_raw, tname, tdob, troles, tcouncil in c_rows:
        t_cid, t_age, op = str(tid_raw), hr._age_on(tdob, today), op_map.get(str(tid_raw), 0)
        if (t_age is None or t_age < ages.ADULT_AGE) or t_cid in admired or op >= 35:
            continue
        motives, prio = [], 0
        if t_cid in succ_ids and (op <= 5 or (ambitious and op <= 20)):
            motives.append("succession"); prio += 40
        if t_cid in grudge_ids or op <= -40:
            motives.append("grudge"); prio += 35
        if (t_cid in spouses and op <= -35 and _marriage_motive_holds(conn, cid, t_cid, traits, t_cid in succ_ids)) or (t_cid in lover_spouses and op <= -20):
            motives.append("marriage"); prio += 30
        if (bool(tcouncil) or bool(_role_keys(troles) & hr.OFFICER_ROLE_KEYS)) and (t_cid in envied or (ambitious and op <= -25)):
            motives.append("office_envy"); prio += 25
        if t_cid in jeal:
            motives.append("jealousy"); prio += 45 + min(30, int(jeal[t_cid]) // 3)
        if not motives:
            continue
        prio += max(0, -op)
        is_child = t_age is not None and t_age < ages.ADULT_AGE
        kill_open = not is_child and not forbid_kill and bool((_DARK_KILL_TRAITS & traits) or compassion <= -20 or honour <= -25 or op <= -65 or "jealousy" in motives) and ("Compassionate" not in traits or op <= -80)
        if intrigue is _UNSET:
            intrigue = int(skills.skill_of(conn, cid, "intrigue") or 0)
        if ruler is _UNSET:
            ruler = hr.lord_of_keep(conn, fort_id) if fort_id else None
        dkind, daim = choose_kind_and_aim(
            conn, fort_id, cid, t_cid, {**ctx_d, "_motives_for_target": motives, "_op_to_target": op},
            decision=None, allow_kill=kill_open, res_ids=res_ids, me_sheet=me_sheet,
            me_food_row=me_food_row, today=today, intrigue=intrigue, ruler=ruler,
            t_dob=tdob, t_row=(troles, tcouncil), spouses=spouses)
        is_pl = bool(pid and t_cid == pid) or ("Player" in (troles or ()))
        out.append((-prio, t_cid, {"cid": t_cid, "name": str(tname or t_cid), "is_player": is_pl, "motives": motives, "allow_kill": kill_open, "default_kind": dkind, "default_aim": daim}))
    out.sort(key=lambda it: (it[0], it[1]))
    return [it[2] for it in out]

def choose_kind_and_aim(conn, fort_id: str, cid: str, target_id: str, ctx: dict | None, decision: dict | str | None = None, *,
                        allow_kill: bool = False, res_ids: set[str] | None = None, me_sheet=_UNSET,
                        me_food_row: tuple | None = None, today: datetime.date | None = None,
                        intrigue: int | None = None, ruler=_UNSET, t_dob=_UNSET, t_row=_UNSET,
                        spouses: set[str] | None = None) -> tuple[str, str]:
    ctx_d, can_kill = (ctx if isinstance(ctx, dict) else {}), bool(allow_kill)
    if can_kill and conn is not None and target_id:
        dob_v = t_dob if t_dob is not _UNSET else ((_one(conn, "MATCH (c:Character {id: $id}) RETURN c.dob", {"id": target_id}) or (None,))[0])
        if dob_v is not None:
            t_age = hr._age_on(dob_v, today if today is not None else hr._game_date(conn))
            if t_age is not None and t_age < ages.ADULT_AGE:
                can_kill = False
    low = " ".join(str(decision.get(k) or "") for k in ("reasoning", "note_to_self", "doing", "aim", "hint")).lower() if isinstance(decision, dict) else (str(decision or "").lower() if isinstance(decision, str) else "")
    if intrigue is None:
        intrigue = int(skills.skill_of(conn, cid, "intrigue") or 0) if (conn is not None and cid) else 0
    me_row = _char_sheet(conn, cid) if me_sheet is _UNSET else me_sheet
    c_roles, traits = (me_row[0], set(me_row[1] or ()) | set(me_row[2] or ())) if me_row else ((), set())
    c_council, c_serves, mil = (str(me_row[3] or ""), str(me_row[4] or ""), int(me_row[5] or 0)) if me_row else ("", "", 0)
    kill_aim = lambda: "poison" if ((intrigue > mil + 2 and mil < 10) or has_food_access(conn, cid, target_id, fort_id, res_ids=res_ids, cid_row=me_food_row, spouses=spouses)) else "blade"
    if low:
        if can_kill and re.search(r"\b(poison|poisoning|cup|draught|venom|hemlock)\b", low):
            return ("kill", "poison")
        if can_kill and re.search(r"\b(blade|knife|dagger|steel|ambush)\b", low):
            return ("kill", "blade")
        if can_kill and re.search(r"\b(slay|dead)\b", low):
            return ("kill", kill_aim())
        if re.search(r"\b(council|vote|board|division|motion)\b", low):
            return ("undermine", "council")
        if re.search(r"\b(dues|coin|aid|relief|tax|tithe|purse|silver)\b", low):
            return ("undermine", "dues")
        if re.search(r"\b(slander|rumour|rumor|shame|name|word|disgrace)\b", low):
            return ("undermine", "slander")
    op = ctx_d.get("_op_to_target")
    if op is None:
        op = _edge_val(conn, cid, target_id, "OPINION_OF") if (conn is not None and cid and target_id) else 0
    motives = set(ctx_d.get("_motives_for_target") or ())
    if not motives and can_kill and conn is not None and cid and target_id:
        d_now = today if today is not None else hr._game_date(conn)
        if target_id in _succession_targets_for(conn, cid, d_now, ctx_d, spouses=spouses):
            motives.add("succession")
        sp_set = spouses if spouses is not None else set(hr._spouses_of(conn, cid))
        if target_id in sp_set and int(op) <= -35 and _marriage_motive_holds(conn, cid, target_id, traits, "succession" in motives):
            motives.add("marriage")
    if can_kill and (bool({"succession", "marriage", "jealousy"} & motives) or int(op) <= -60 or bool({"Murderer", "Sadistic", "Vengeful"} & traits)):
        return ("kill", kill_aim())
    tr = (_one(conn, "MATCH (c:Character {id: $id}) RETURN c.roles, coalesce(c.council_of, '')", {"id": target_id}) if (conn is not None and target_id) else None) if t_row is _UNSET else t_row
    t_roles, t_council = (tr[0], str(tr[1] or "")) if tr else ((), "")
    rlr = (hr.lord_of_keep(conn, fort_id) if (conn is not None and fort_id) else None) if ruler is _UNSET else ruler
    if c_council or (rlr and target_id == rlr) or t_council or (_role_keys(t_roles) & hr.OFFICER_ROLE_KEYS):
        return ("undermine", "council")
    if conn is not None and target_id and lieges.top_title(conn, target_id) and _is_payer_of(conn, cid, target_id, c_roles, c_council, c_serves, fort_id, ruler=rlr):
        return ("undermine", "dues")
    return ("undermine", "slander")

def _candidate_pool_sheet(conn, fort_id: str, plot: dict, members: list[dict], player_id: str, now_min: int):
    pid, det = str(player_id or "") or str(lieges.player_id(conn) or ""), _detail_of(plot)
    excl = {str(plot.get("leader_id") or ""), str(plot.get("target_id") or ""), pid}
    excl |= {str(m["cid"]) for m in (members or ()) if m.get("cid")} | {str(x) for x in (det.get("refused") or ()) if x}
    pr = det.get("pending_recruit")
    if isinstance(pr, dict) and pr.get("cid"):
        at_min = int(pr.get("at") or 0)
        if now_min <= 0 or at_min <= 0 or (int(now_min) - at_min) <= 120:
            excl.add(str(pr["cid"]))
    if det.get("pending_recruit_cid"):
        excl.add(str(det["pending_recruit_cid"]))
    excl.discard("")
    pool = sorted(set(hr._fort_resident_ids(conn, fort_id)) - excl)
    if not pool:
        return [], {}, {}, hr._game_date(conn)
    c_rows = _rows(conn, "MATCH (c:Character) WHERE c.id IN $ids AND coalesce(c.is_dead, false) = false RETURN c.id, c.name, c.dob, c.roles ORDER BY c.id ASC", {"ids": pool})
    leader_id, target_id = str(plot.get("leader_id") or ""), str(plot.get("target_id") or "")
    q_op = "MATCH (a:Character)-[r:OPINION_OF]->(:Character {id: $b}) WHERE a.id IN $ids RETURN a.id, coalesce(r.score, 0)"
    op_ldr = {str(a): int(sc or 0) for a, sc in _rows(conn, q_op, {"b": leader_id, "ids": pool})} if leader_id else {}
    op_tgt = {str(a): int(sc or 0) for a, sc in _rows(conn, q_op, {"b": target_id, "ids": pool})} if target_id else {}
    return c_rows, op_ldr, op_tgt, hr._game_date(conn)

def recruitable_candidates(conn, fort_id: str, plot: dict, members: list[dict], locations: dict | None, player_id: str, now_min: int) -> list[dict]:
    if conn is None or not fort_id or not isinstance(plot, dict):
        return []
    c_rows, op_ldr, op_tgt, today = _candidate_pool_sheet(conn, fort_id, plot, members, player_id, int(now_min or 0))
    if not c_rows:
        return []
    key_jobs = _KEY_JOBS_BY_AIM.get(str(plot.get("aim") or ""), frozenset())
    have_jobs = {str(m.get("job") or "") for m in (members or ()) if m.get("role") in ("leader", "recruit")}
    need_key = bool(key_jobs and not (have_jobs & key_jobs))
    ldr_room = (locations or {}).get(str(plot.get("leader_id") or "")) if isinstance(locations, dict) else None
    p_job = {**plot, "court_id": str(plot.get("court_id") or fort_id)}
    held_ids = gaoled_ids(conn, [str(r[0]) for r in c_rows], int(today.toordinal()))
    target_id = str(plot.get("target_id") or "")
    target_loved = ({str(r[0]) for r in _rows(
        conn,
        "MATCH (:Character {id: $t})-[:MARRIED_TO|IS_LOVER]-(p:Character) "
        "WHERE coalesce(p.is_dead, false) = false RETURN DISTINCT p.id",
        {"t": target_id})} if target_id else set())
    target_rivals = ({str(r[0]) for r in _rows(
        conn,
        "MATCH (:Character {id: $t})-[:IS_RIVAL]-(p:Character) "
        "WHERE coalesce(p.is_dead, false) = false RETURN DISTINCT p.id",
        {"t": target_id})} if (target_id and target_loved) else set())
    ranked: list[tuple[int, str, dict]] = []
    key_ranked: list[tuple[int, str, dict]] = []
    other_ranked: list[tuple[int, str, dict]] = []
    for cid_raw, cname, cdob, croles in c_rows:
        c_cid, c_age = str(cid_raw), hr._age_on(cdob, today)
        if "Player" in (croles or ()) or c_age is None or c_age < ages.ADULT_AGE or c_cid in held_ids:
            continue
        if c_cid in target_loved and op_tgt.get(c_cid, 0) >= 25 and c_cid not in target_rivals:
            continue
        jb = job_for_member(conn, c_cid, p_job)
        base_score = op_ldr.get(c_cid, 0) - op_tgt.get(c_cid, 0) + (
            4 if (ldr_room and isinstance(locations, dict) and locations.get(c_cid) == ldr_room) else 0)
        entry = {"cid": c_cid, "name": str(cname or c_cid), "is_player": False, "job": jb, "post": _post_of(croles)}
        if need_key:
            (key_ranked if jb in key_jobs else other_ranked).append((-base_score, c_cid, entry))
        else:
            score = base_score + (20 if jb in key_jobs else 0)
            ranked.append((-score, c_cid, entry))
    if need_key:
        key_ranked.sort(key=lambda it: (it[0], it[1]))
        reserved = key_ranked[:2]
        rest = sorted(key_ranked[2:] + other_ranked, key=lambda it: (it[0], it[1]))
        return [it[2] for it in reserved + rest]
    ranked.sort(key=lambda it: (it[0], it[1]))
    return [it[2] for it in ranked]

def support_candidates(conn, fort_id: str, plot: dict, members: list[dict], player_id: str, now_min: int = 0) -> list[dict]:
    if conn is None or not fort_id or not isinstance(plot, dict):
        return []
    c_rows, op_ldr, op_tgt, today = _candidate_pool_sheet(conn, fort_id, plot, members, player_id, int(now_min or 0))
    if not c_rows:
        return []
    plot_id = str(plot.get("id") or "")
    would_be = set(plots.would_be_supporters(conn, plot_id)) if plot_id else set()
    held_ids = gaoled_ids(conn, [str(r[0]) for r in c_rows], int(today.toordinal()))
    ranked: list[tuple[int, int, str, dict]] = []
    for cid_raw, cname, cdob, croles in c_rows:
        c_cid, c_age = str(cid_raw), hr._age_on(cdob, today)
        if "Player" in (croles or ()) or c_age is None or c_age < ages.ADULT_AGE or c_cid in held_ids:
            continue
        ol, ot = op_ldr.get(c_cid, 0), op_tgt.get(c_cid, 0)
        in_wb = c_cid in would_be
        if not in_wb and not (ot <= -25 and ol >= 15):
            continue
        ranked.append((0 if in_wb else 1, -(ol - ot), c_cid, {"cid": c_cid, "name": str(cname or c_cid), "is_player": False, "post": _post_of(croles)}))
    ranked.sort(key=lambda it: (it[0], it[1], it[2]))
    return [it[3] for it in ranked]

def plot_offers_for(conn, fort_id: str, member: dict | str, ctx: dict | None, locations: dict | None, player_id: str, now_min: int) -> dict:
    cid = str(member.get("cid") or "") if isinstance(member, dict) else str(member or "")
    if conn is None or not cid:
        return {"plot": None, "choices": (), "targets": {}}
    pid, now_i = str(player_id or "") or str(lieges.player_id(conn) or ""), int(now_min or 0)
    mine = plots.plots_of(conn, cid, roles=("leader", "recruit"), active_only=True)
    active = [p for p in mine if is_c2_plot(p)]
    if not active:
        if any(_detail_of(p).get("c4_plot") for p in mine):
            return {"plot": None, "choices": (), "targets": {}}   # already plotting off the stage: no second plot
        targets = candidate_targets_for(conn, fort_id, cid, ctx, player_id=pid)[:4]
        return {"plot": None, "choices": ("begin_plot",) if targets else (), "targets": {"begin_plot": targets}}
    active.sort(key=lambda p: (0 if str(p.get("leader_id") or "") == cid else 1, str(p.get("id") or "")))
    plot = active[0]
    plot_id = str(plot["id"])
    members = plots.members_of(conn, plot_id)
    me_m = next((m for m in members if str(m.get("cid") or "") == cid), None)
    my_role = str((me_m or {}).get("role") or ("leader" if str(plot.get("leader_id") or "") == cid else "recruit"))
    my_job = str((me_m or {}).get("job") or "") or job_for_member(conn, cid, plot)
    sr = compute_strength_and_risk(conn, plot, members)
    state = str(plot.get("state") or "brewing")
    is_ripe = state == "ripe"
    rem = max(0, int(plot.get("ripe_min") or 0) - now_i)
    ripeness_word = RIPENESS_WORDS[3] if is_ripe else (RIPENESS_WORDS[2] if rem <= 1440 else (RIPENESS_WORDS[1] if rem <= 3600 else RIPENESS_WORDS[0]))
    can_strike, strike_mode = False, "not yet ripe"
    try:
        from db import plot_strike as _ps
        can_strike, strike_mode = _ps.can_strike_now(conn, fort_id, plot, members, locations, pid, now_i)
    except ImportError:
        can_strike, strike_mode = False, "not yet ripe"
    raw_plot_view = {
        "plot_id": plot_id, "my_role": my_role, "my_job": my_job,
        "kind": str(plot.get("kind") or ""), "aim": str(plot.get("aim") or ""), "state": state,
        "leader_id": str(plot.get("leader_id") or ""), "target_id": str(plot.get("target_id") or ""),
        "recruits": [{"cid": str(m["cid"]), "job": str(m.get("job") or "")} for m in members if m.get("role") == "recruit"],
        "supporter_count_word": sr["supporter_count_word"], "ripeness_word": ripeness_word, "is_ripe": is_ripe,
        "missing_need": sr["missing_need"], "odds_word": sr["odds_word"], "risk_word": sr["risk_word"],
        "can_strike": bool(can_strike), "strike_mode": str(strike_mode or ""),
    }
    if my_role != "leader":
        return {"plot": raw_plot_view, "choices": (), "targets": {}}
    choices, targets_out = [], {}
    rec_cands = recruitable_candidates(conn, fort_id, plot, members, locations, pid, now_i)[:4]
    if rec_cands:
        choices.append("recruit"); targets_out["recruit"] = rec_cands
    sup_cands = support_candidates(conn, fort_id, plot, members, pid, now_min)[:4]
    if sup_cands:
        choices.append("seek_support"); targets_out["seek_support"] = sup_cands
    if can_strike:
        choices.append("strike_plot")
    choices.append("abandon_plot")
    return {"plot": raw_plot_view, "choices": tuple(choices), "targets": targets_out}

def begin_plot(conn, fort_id: str, leader_cid: str, target_cid: str, now_min: int, *, ctx: dict | None = None, decision: dict | str | None = None, place_id: str = "") -> dict:
    if conn is None or not leader_cid or not target_cid:
        return {"ok": False, "plot_id": None, "kind": "", "aim": ""}
    ctx_d = ctx if isinstance(ctx, dict) else {}
    cands = candidate_targets_for(conn, fort_id, leader_cid, ctx_d, player_id=str(ctx_d.get("player_id") or ""))
    hit = next((c for c in cands if c["cid"] == target_cid), None)
    if not hit:
        return {"ok": False, "plot_id": None, "kind": "", "aim": ""}
    kind, aim = choose_kind_and_aim(conn, fort_id, leader_cid, target_cid, {**ctx_d, "_motives_for_target": hit["motives"]}, decision=decision, allow_kill=bool(hit["allow_kill"]))
    stub = {"kind": kind, "aim": aim, "leader_id": leader_cid, "target_id": target_cid, "court_id": str(fort_id or ""), "secrecy": plots.DEFAULT_SECRECY}
    leader_job = job_for_member(conn, leader_cid, stub)
    init_str = compute_strength_and_risk(conn, stub, [{"cid": leader_cid, "role": "leader", "job": leader_job}])["strength"]
    now_i = int(now_min or 0)
    ripe_min = now_i + RIPE_DAYS_KEEP * 1440 + int(720 * de.h01(f"ripe|{leader_cid}|{target_cid}|{now_i // 1440}"))
    pid = plots.create_plot(
        conn, kind=kind, aim=aim, leader_id=leader_cid, target_id=target_cid,
        court_id=str(fort_id or ""), started_min=now_i, ripe_min=ripe_min,
        strength=init_str, leader_job=leader_job, place_id=str(place_id or ""),
        detail={"c2_plot": True, "refused": [], "leaks": 0}, record_deed=True,
    )
    return {"ok": bool(pid), "plot_id": pid, "kind": kind if pid else "", "aim": aim if pid else ""}

def _resolve_support_accept(conn, plot: dict, leader_cid: str, candidate_cid: str) -> bool:
    target_id, kind = str(plot.get("target_id") or ""), str(plot.get("kind") or "")
    op_ldr, op_tgt = _edge_val(conn, candidate_cid, leader_cid, "OPINION_OF"), _edge_val(conn, candidate_cid, target_id, "OPINION_OF")
    tr_ldr = _edge_val(conn, candidate_cid, leader_cid, "TRUST_OF")
    fr_ldr, fr_tgt = _edge_val(conn, candidate_cid, leader_cid, "FEAR_OF"), _edge_val(conn, candidate_cid, target_id, "FEAR_OF")
    trow = _one(conn, "MATCH (c:Character {id: $id}) RETURN c.visible_traits, c.hidden_traits", {"id": candidate_cid})
    traits = (set(trow[0] or ()) | set(trow[1] or ())) if trow else set()
    vals = temperament.values_of(conn, candidate_cid)
    honour, compassion = int(vals.get("honour", 0)), int(vals.get("compassion", 0))
    score = 0.50 * op_ldr - 0.65 * op_tgt + 0.25 * tr_ldr + 0.20 * fr_ldr - 0.30 * fr_tgt
    if {"Deceitful", "Ambitious", "Schemer", "Vengeful"} & traits:
        score += 12.0
    if {"Honest", "Just", "Loyal"} & traits:
        score -= 14.0
    if "Craven" in traits:
        score -= 14.0
    if kind == "kill":
        if "Compassionate" in traits and op_tgt > -80:
            return False
        score += -16.0 if compassion >= 25 else (10.0 if compassion <= -20 else 0.0)
    score += -12.0 if honour >= 25 else (10.0 if honour <= -20 else 0.0)
    return score >= 18.0

def seek_support(conn, fort_id: str, leader_cid: str, candidate_cid: str, now_min: int, *, place_id: str = "") -> dict:
    if conn is None or not leader_cid or not candidate_cid:
        return {"ok": False, "outcome": "invalid"}
    led = [p for p in plots.plots_of(conn, leader_cid, roles=("leader",), active_only=True) if is_c2_plot(p) and (not fort_id or not p.get("court_id") or str(p.get("court_id")) == fort_id)]
    if not led:
        return {"ok": False, "outcome": "no_plot"}
    plot = led[0]
    plot_id = str(plot["id"])
    pid_player = str(lieges.player_id(conn) or "")
    if candidate_cid in {leader_cid, str(plot.get("target_id") or ""), pid_player}:
        return {"ok": False, "outcome": "ineligible", "plot_id": plot_id}
    crow = _one(conn, "MATCH (c:Character {id: $id}) RETURN c.dob, coalesce(c.is_dead, false), c.roles", {"id": candidate_cid})
    if not crow or bool(crow[1]) or "Player" in (crow[2] or ()):
        return {"ok": False, "outcome": "ineligible", "plot_id": plot_id}
    c_age = hr._age_on(crow[0], hr._game_date(conn))
    if c_age is None or c_age < ages.ADULT_AGE or any(str(m.get("cid") or "") == candidate_cid for m in plots.members_of(conn, plot_id)):
        return {"ok": False, "outcome": "ineligible", "plot_id": plot_id}
    now_i = int(now_min or 0)
    old_sec = int(plot.get("secrecy") if plot.get("secrecy") is not None else plots.DEFAULT_SECRECY)
    if candidate_cid in set(plots.would_be_supporters(conn, plot_id)) or _resolve_support_accept(conn, plot, leader_cid, candidate_cid):
        if not plots.add_member(conn, plot_id, candidate_cid, "supporter", job="", since_min=now_i, place_id=str(place_id or ""), record_deed=True):
            return {"ok": False, "outcome": "add_failed", "plot_id": plot_id}
        new_sec = max(0, old_sec - 4)
        new_str = compute_strength_and_risk(conn, {**plot, "secrecy": new_sec}, plots.members_of(conn, plot_id))["strength"]
        plots.step_plot(conn, plot_id, now_i, strength=new_str, secrecy=new_sec)
        return {"ok": True, "outcome": "pledged", "plot_id": plot_id}
    det = dict(_detail_of(plot))
    refused = list(det.get("refused") or [])
    if candidate_cid not in refused:
        refused.append(candidate_cid)
    det["refused"] = refused
    plots.save_detail(conn, plot_id, det)
    begun_id = begun_deed_id(plot_id)
    if begun_id:
        deeds.learn(conn, candidate_cid, begun_id, "told", now_i, queue=False, source=leader_cid)
    plots.step_plot(conn, plot_id, now_i, secrecy=max(0, old_sec - 6))
    return {"ok": True, "outcome": "declined", "plot_id": plot_id}

def abandon_plot(conn, plot_id: str, leader_cid: str, now_min: int) -> bool:
    if conn is None or not plot_id or not leader_cid:
        return False
    plot = plots.get_plot(conn, str(plot_id))
    if not plot or str(plot.get("leader_id") or "") != str(leader_cid) or str(plot.get("state") or "") not in plots.ACTIVE_STATES:
        return False
    det = dict(_detail_of(plot))
    if det.get("armed_night_ambush") or "armed_at_min" in det:
        det.pop("armed_night_ambush", None)
        det.pop("armed_at_min", None)
        plots.save_detail(conn, str(plot_id), det)
    ok = bool(plots.set_state(conn, str(plot_id), "abandoned", now_min=int(now_min or 0)))
    if ok:
        try:
            from db import affect as _aff
            _aff.comfort(conn, str(leader_cid), "release", now_min=int(now_min or 0))
        except Exception as exc:
            print(f"[affect] abandon_plot release skipped: {exc}")
    return ok
