"""Commodities & Production — Phase A6: War and Want (db/econ_war.py).

Weekly army feeding from county stores, ravaging of enemy counties, hunger
banner attrition, and coastal blockade computation.
"""
import json
import math

from db import econ
from db import econ_catalog as ec
from db import manpower
from db import war_engine as we


def is_cut(econ_st, cid="", fort=""):
    """True when `cid` or `fort` is cut off by active siege lines (inland or coastal)."""
    if not isinstance(econ_st, dict):
        return False
    fn = getattr(econ, "is_siege_cut", None)
    if cid and (bool(fn(econ_st, cid)) if callable(fn) else cid in (econ_st.get("siege_cut") or ())):
        return True
    ffn = getattr(econ, "is_fort_besieged", None)
    return bool(fort and (bool(ffn(econ_st, fort)) if callable(ffn) else fort in (econ_st.get("siege_forts") or ())))


def sync_siege_lines(conn, econ_st=None):
    """Immediately refresh `siege_cut` and `siege_forts` on `econ_state` when a
    siege invests, falls, lifts, or ends at peace so consumers never see a 1..6d
    stale window between weekly `hosts_eat` sweeps."""
    own = econ_st is None
    with econ.ECON_LOCK:
        st = econ.load(conn) if own else econ_st
        if not isinstance(st, dict) or not st.get("seeded_day"):
            return [], []
        raw_wars = _rows(
            conn,
            "MATCH (w:WarNode) WHERE w.status = 'raging' "
            "RETURN w.id, w.goal_title, w.detail ORDER BY w.id",
        )
        raw_hosts = _rows(
            conn,
            "MATCH (h:HostNode) WHERE h.state = 'besieging' AND h.banners > 0 "
            "RETURN h.war_id, h.loc_id, h.target_loc ORDER BY h.id",
        )
        extra, wars = [], {}
        for wid, gt, raw_d in raw_wars:
            sg = we._det(raw_d).get("siege") or {}
            if sg.get("target_loc"):
                extra.append(str(sg["target_loc"]))
            wars[str(wid)] = {"goal_title": gt or "", "sg": sg}
        live_hosts = [(str(wid), str(loc_id or ""), str(tloc or ""))
                      for wid, loc_id, tloc in raw_hosts if str(wid) in wars]
        for _wid, loc_id, tloc in live_hosts:
            if loc_id:
                extra.append(loc_id)
            if tloc:
                extra.append(tloc)
        geo = _ensure_geo(conn, extra_locs=extra) if (wars or live_hosts) else None
        cut, forts, town_cut = set(), set(), set()
        if geo is not None:
            for w in wars.values():
                sg = w["sg"]
                if sg.get("invest_day") and not sg.get("fallen_day"):
                    sloc = str(sg.get("target_loc") or "")
                    stitle = str(sg.get("target_title") or w["goal_title"] or "")
                    scid = geo["loc_to_county"].get(sloc) or geo["title_county"].get(stitle) or ""
                    if scid:
                        cut.add(scid)
                        if sg.get("stage") == "town":
                            town_cut.add(scid)
                    sfid = sloc or (we._county_fort(conn, stitle) or "")
                    if sfid:
                        forts.add(sfid)
            for _wid, loc_id, tloc in live_hosts:
                for lid in (loc_id, tloc):
                    if lid:
                        cid = geo["loc_to_county"].get(lid) or ""
                        if cid:
                            cut.add(cid)
                if tloc:
                    forts.add(tloc)
        new_cut, new_forts, new_town = sorted(cut), sorted(forts), sorted(town_cut)
        if (st.get("siege_cut") != new_cut or st.get("siege_forts") != new_forts
                or st.get("town_siege_counties") != new_town):
            st["siege_cut"] = new_cut
            st["siege_forts"] = new_forts
            st["town_siege_counties"] = new_town
            if own:
                econ.save(conn, st)
        return new_cut, new_forts


# 1 banner = 1 man (Review RV F05; plans/commodities-w2-build.md:111)
MEN_PER_BANNER = 1
WEEKLY_CAMPAIGN_PD_PER_MAN = 7
RAVAGE_NEED_MULT = 2
RAVAGE_UNREST_DELTA = 5
HUNGER_LOSS_RATE = 0.05


def _rows(conn, q, p=None):
    res = conn.execute(q, p or {})
    out = []
    while res.has_next():
        out.append(res.get_next())
    return out


def _ensure_geo(conn, extra_locs=()):
    """Per-connection cached map & title lookup tables for `hosts_eat`."""
    geo = conn.__dict__.get("_sov_econ_war_geo")
    if geo is None:
        county_name = {}
        loc_to_county = {}
        for cid, cname in _rows(
            conn,
            "MATCH (c:LocationNode) WHERE c.type = 'County' "
            "RETURN c.id, c.name ORDER BY c.id",
        ):
            cid_s = str(cid)
            county_name[cid_s] = str(cname or cid_s)
            loc_to_county[cid_s] = cid_s

        for nid, cid in _rows(
            conn,
            "MATCH (c:LocationNode {type: 'County'})-[:CONTAINS*1..3]->(n:LocationNode) "
            "RETURN n.id, c.id ORDER BY n.id, c.id",
        ):
            loc_to_county.setdefault(str(nid), str(cid))

        coastal_counties = {
            str(cid)
            for (cid,) in _rows(
                conn,
                "MATCH (c:LocationNode {type: 'County'})-[:BORDERS]-"
                "(s:LocationNode {type: 'Sea'}) "
                "RETURN DISTINCT c.id ORDER BY c.id",
            )
        }

        county_title = {}
        title_county = {}
        title_name = {}
        non_count_tids = []
        for tid, tier, tname, lid, ltype in _rows(
            conn,
            "MATCH (t:TitleNode)-[:CAPITAL_LOCATION]->(l:LocationNode) "
            "RETURN t.id, t.tier, t.name, l.id, l.type ORDER BY t.id, l.id",
        ):
            tid_s = str(tid)
            lid_s = str(lid)
            title_name[tid_s] = str(tname or tid_s)
            if str(ltype or "") == "County":
                title_county.setdefault(tid_s, lid_s)
                if str(tier or "") == "Count":
                    county_title.setdefault(lid_s, tid_s)
            else:
                non_count_tids.append(tid_s)

        if non_count_tids:
            try:
                seat_map = manpower.realm_seat_counties(conn, non_count_tids)
                for tid_s, scid in (seat_map or {}).items():
                    if scid:
                        title_county.setdefault(str(tid_s), str(scid))
            except Exception:
                pass

        geo = {
            "county_name": county_name,
            "loc_to_county": loc_to_county,
            "coastal_counties": coastal_counties,
            "county_title": county_title,
            "title_county": title_county,
            "title_name": title_name,
        }
        conn.__dict__["_sov_econ_war_geo"] = geo
    else:
        if not geo["coastal_counties"]:
            try:
                geo["coastal_counties"] = {
                    str(cid)
                    for (cid,) in _rows(
                        conn,
                        "MATCH (c:LocationNode {type: 'County'})-[:BORDERS]-"
                        "(s:LocationNode {type: 'Sea'}) "
                        "RETURN DISTINCT c.id ORDER BY c.id",
                    )
                }
            except Exception:
                pass

    missing = [str(x) for x in (extra_locs or ()) if x and str(x) not in geo["loc_to_county"]]
    if missing:
        try:
            for nid, cid in _rows(
                conn,
                "MATCH (c:LocationNode {type: 'County'})-[:CONTAINS*1..3]->(n:LocationNode) "
                "WHERE n.id IN $ids RETURN n.id, c.id ORDER BY n.id, c.id",
                {"ids": sorted(set(missing))},
            ):
                geo["loc_to_county"].setdefault(str(nid), str(cid))
        except Exception:
            pass
    return geo


def _player_id(conn) -> str:
    """Return the player character id (the way finance modules find it)."""
    rows = _rows(
        conn,
        "MATCH (p:Character) WHERE 'Player' IN p.roles "
        "RETURN p.id ORDER BY p.id LIMIT 1",
    )
    return str(rows[0][0]) if rows and rows[0][0] else ""


def _political_maps(conn):
    """Return (liege_map, holder_map) for titles."""
    liege_map = {}
    for a, b in _rows(
        conn,
        "MATCH (a:TitleNode)-[:DE_FACTO_VASSAL_OF]->(b:TitleNode) "
        "RETURN a.id, b.id ORDER BY a.id, b.id",
    ):
        liege_map.setdefault(str(a), str(b))

    holder_map = {}
    for tid, cid in _rows(
        conn,
        "MATCH (c:Character)-[:HOLDS_TITLE]->(t:TitleNode) "
        f"WHERE {we.de.alive('c')} RETURN t.id, c.id ORDER BY t.id, c.id",
    ):
        holder_map.setdefault(str(tid), str(cid))
    return liege_map, holder_map


def _host_county(host: dict, war: dict | None, d_ord: int, geo: dict) -> str:
    """Resolve the county `host` stands or marches in on `d_ord`:
    - `_plan_county(detail, d_ord)` for a routed march,
    - the county containing `loc_id` when camped or besieging,
    - its `owner_title`'s home county for a Tier-B march with no route (or
      an unplaced host at home).
    """
    state = str(host.get("state") or "")
    det_h = we._det(host.get("detail"))
    loc_to_c = geo["loc_to_county"]
    title_to_c = geo["title_county"]

    if state == "marching":
        planned = we._plan_county(det_h, int(d_ord))
        if planned:
            return str(loc_to_c.get(str(planned), str(planned)))
        march_eta = int(det_h.get("march_eta") or 0)
        if march_eta and int(d_ord) < march_eta:
            mfrom = str(det_h.get("march_from") or "")
            if mfrom in loc_to_c:
                return loc_to_c[mfrom]
            return str(title_to_c.get(str(host.get("owner_title") or ""), ""))
        # Tier-B march without route plan (or arrived fallback): pick en-route/goal county, not home.
        tloc = str(host.get("target_loc") or "")
        if tloc in loc_to_c:
            return loc_to_c[tloc]
        if war:
            sg = we._det(war.get("detail")).get("siege") or {}
            sloc, stitle = str(sg.get("target_loc") or ""), str(sg.get("target_title") or war.get("goal_title") or "")
            if sloc in loc_to_c:
                return loc_to_c[sloc]
            if stitle in title_to_c:
                return title_to_c[stitle]
        return str(title_to_c.get(str(host.get("owner_title") or ""), ""))

    loc = str(host.get("loc_id") or "")
    if loc and loc in loc_to_c:
        return loc_to_c[loc]

    if state == "besieging":
        tloc = str(host.get("target_loc") or "")
        if tloc and tloc in loc_to_c:
            return loc_to_c[tloc]
        if war:
            sg = we._det(war.get("detail")).get("siege") or {}
            sloc = str(sg.get("target_loc") or "")
            if sloc and sloc in loc_to_c:
                return loc_to_c[sloc]
            stitle = str(sg.get("target_title") or war.get("goal_title") or "")
            if stitle and stitle in title_to_c:
                return title_to_c[stitle]

    fallback = str(title_to_c.get(str(host.get("owner_title") or ""), ""))
    print(f"[econ_war] host {host.get('id')} ({state}) loc_id={loc!r} has no containing county; falling back to {fallback!r}")
    return fallback


def _is_enemy_county(
    cid: str,
    host: dict,
    war: dict | None,
    geo: dict,
    liege_map: dict,
) -> bool:
    """True when `cid`'s top liege (or the title in its de-facto chain closest to
    the county) stands on the OTHER side of `host`'s war."""
    if not cid or not war:
        return False
    side = str(host.get("side") or "")
    if side == "attacker":
        own_tops = set(we.side_tops(war, "attacker"))
        other_tops = set(we.side_tops(war, "defender"))
        if war.get("goal_title"):
            other_tops.add(str(war["goal_title"]))
    elif side == "defender":
        own_tops = set(we.side_tops(war, "defender"))
        other_tops = set(we.side_tops(war, "attacker"))
    else:
        return False

    owner_t = str(host.get("owner_title") or "")
    if owner_t:
        own_tops.add(owner_t)

    ctid = geo["county_title"].get(cid)
    if not ctid:
        return False

    cur = ctid
    seen = set()
    while cur and cur not in seen and len(seen) < 8:
        if cur in own_tops and cur not in other_tops:
            return False
        if cur in other_tops:
            return True
        seen.add(cur)
        cur = liege_map.get(cur)
    return False


def _eat_county_food(st: dict, cid: str, want_pd: int) -> int:
    """Take up to `want_pd` person-days of food from county `cid`'s store via
    `econ.take` in `ec.EAT_ORDER`. Returns integer person-days taken."""
    if not isinstance(st, dict) or not cid or want_pd <= 0:
        return 0
    c = econ.county(st, cid)
    stock = c.get("stock") or {}
    rem_pd = float(want_pd)
    taken_pd = 0.0
    for g in ec.EAT_ORDER:
        if rem_pd <= 0.0:
            break
        have = float(stock.get(g, 0.0) or 0.0)
        if have <= 0.0:
            continue
        pd_per = float(ec.good_food_pd(g))
        if pd_per <= 0.0:
            continue
        avail_pd = have * pd_per
        if avail_pd <= rem_pd + 1e-9:
            took_u = econ.take(st, cid, g, have)
            taken_pd += took_u * pd_per
            rem_pd = max(0.0, rem_pd - took_u * pd_per)
        else:
            want_u = round(rem_pd / pd_per, 2)
            if want_u <= 0.0:
                want_u = 0.01
            took_u = econ.take(st, cid, g, min(have, want_u))
            taken_pd += took_u * pd_per
            rem_pd = 0.0
            break
    return min(int(round(want_pd)), int(round(taken_pd)))


def hosts_eat(conn, st: dict, fin_state: dict, d_ord: int, events=None) -> dict:
    """Weekly army feeding, ravaging, hunger attrition, and blockade update.

    Mutates `st` and `fin_state` in memory (never calls `econ.load` or `econ.save`).
    Replay-safe per host via `st["hosts"][hid]["week"]`.
    """
    if not isinstance(st, dict) or conn is None:
        return {"tidings": [], "eaten": {}, "ravaged": [], "hungry": [], "blockade": []}

    d_ord = int(d_ord or 0)
    wk = d_ord // 7
    hosts_st = st.setdefault("hosts", {})
    deed_marks = st.setdefault("deed_marks", {})

    # 1. ONE query for live hosts (camped | marching | besieging)
    raw_hosts = _rows(
        conn,
        "MATCH (h:HostNode) "
        "WHERE h.state IN ['camped', 'marching', 'besieging'] "
        "RETURN h.id, h.war_id, h.owner_title, h.side, h.banners, "
        "h.state, h.loc_id, h.detail, h.commander_cid, h.target_loc "
        "ORDER BY h.id",
    )
    if not raw_hosts:
        st["blockade"] = []
        st["siege_cut"] = []
        st["siege_forts"] = []
        st["town_siege_counties"] = []
        return {"tidings": [], "eaten": {}, "ravaged": [], "hungry": [],
                "blockade": [], "siege_cut": [], "siege_forts": []}

    h_keys = (
        "id",
        "war_id",
        "owner_title",
        "side",
        "banners",
        "state",
        "loc_id",
        "detail",
        "commander_cid",
        "target_loc",
    )
    hosts = [dict(zip(h_keys, r)) for r in raw_hosts]

    # 2. Batched lookup of the wars these hosts belong to
    wids = sorted({str(h["war_id"]) for h in hosts if h.get("war_id")})
    wars = {}
    if wids:
        w_keys = ("id", "attacker_title", "defender_title", "goal_title", "status", "detail")
        for r in _rows(
            conn,
            "MATCH (w:WarNode) WHERE w.id IN $wids "
            "RETURN w.id, w.attacker_title, w.defender_title, w.goal_title, "
            "w.status, w.detail ORDER BY w.id",
            {"wids": wids},
        ):
            w = dict(zip(w_keys, r))
            wars[str(w["id"])] = w

    extra_locs = []
    for h in hosts:
        if h.get("loc_id"):
            extra_locs.append(str(h["loc_id"]))
        if h.get("target_loc"):
            extra_locs.append(str(h["target_loc"]))
    for w in wars.values():
        sg = we._det(w.get("detail")).get("siege") or {}
        if sg.get("target_loc"):
            extra_locs.append(str(sg["target_loc"]))

    geo = _ensure_geo(conn, extra_locs=extra_locs)
    wids_key = (tuple(wids), int(d_ord))
    liege_map, holder_map = _political_maps(conn)
    geo["liege_map"] = liege_map
    geo["holder_map"] = holder_map
    geo["pol_wids"] = wids_key
    player_cid = _player_id(conn)

    # Compute coastal blockade + inland/coastal siege_cut + besieged forts + Stage-1 town sieges
    coastal = geo["coastal_counties"]
    blockade_set, siege_cut_set, siege_forts_set, town_siege_set = set(), set(), set(), set()
    for w in wars.values():
        sg = we._det(w.get("detail")).get("siege") or {}
        if sg.get("invest_day") and not sg.get("fallen_day"):
            sloc = str(sg.get("target_loc") or "")
            stitle = str(sg.get("target_title") or w.get("goal_title") or "")
            scid = geo["loc_to_county"].get(sloc) or geo["title_county"].get(stitle) or ""
            if scid:
                siege_cut_set.add(scid)
                if sg.get("stage") == "town":
                    town_siege_set.add(scid)
                if scid in coastal:
                    blockade_set.add(scid)
            sfid = sloc or (we._county_fort(conn, stitle) or "")
            if sfid:
                siege_forts_set.add(sfid)

    host_places = []
    for h in hosts:
        w = wars.get(str(h.get("war_id") or ""))
        cid = _host_county(h, w, d_ord, geo)
        is_enemy = _is_enemy_county(cid, h, w, geo, liege_map)
        host_places.append((h, w, cid, is_enemy))
        if cid and cid in coastal and (is_enemy or h.get("state") == "besieging"):
            blockade_set.add(cid)
        if h.get("state") == "besieging":
            if cid:
                siege_cut_set.add(cid)
            tloc = str(h.get("target_loc") or "")
            tcid = geo["loc_to_county"].get(tloc) or ""
            if tcid:
                siege_cut_set.add(tcid)
                if tcid in coastal:
                    blockade_set.add(tcid)
            if tloc:
                siege_forts_set.add(tloc)

    st["blockade"] = sorted(blockade_set)
    st["siege_cut"] = sorted(siege_cut_set)
    st["siege_forts"] = sorted(siege_forts_set)
    st["town_siege_counties"] = sorted(town_siege_set)

    tidings = []
    eaten_by_county = {}
    ravaged_counties = []
    hungry_hosts = []

    for h, w, cid, is_enemy in host_places:
        hid = str(h["id"])
        hrec = hosts_st.setdefault(hid, {"hungry_weeks": 0, "week": -1})
        prev_wk = hrec.get("week")
        if prev_wk is not None and int(prev_wk) >= wk:
            continue
        hrec["week"] = int(wk)

        banners = max(0, int(h.get("banners") or 0))
        if banners <= 0 or not cid:
            print(f"[econ_war] host {hid} skipped (banners={banners}, county={cid!r})")
            continue

        men = banners * MEN_PER_BANNER
        need_pd = men * WEEKLY_CAMPAIGN_PD_PER_MAN
        want_pd = need_pd * RAVAGE_NEED_MULT if is_enemy else need_pd
        taken_pd = _eat_county_food(st, cid, want_pd)
        eaten_by_county[cid] = eaten_by_county.get(cid, 0) + taken_pd

        if is_enemy:
            c_rec = econ.county(st, cid)
            c_rec["ravaged_week"] = int(wk if wk > 0 else 1)
            if cid not in ravaged_counties:
                ravaged_counties.append(cid)

            ctid = geo["county_title"].get(cid) or ""
            if isinstance(fin_state, dict) and ctid:
                unrest = fin_state.setdefault("unrest", {})
                unrest[ctid] = max(0, min(100, int(unrest.get(ctid) or 0) + RAVAGE_UNREST_DELTA))

            cname = we._strip(geo["county_name"].get(cid) or cid)
            owner_t = str(h.get("owner_title") or "")
            owner_name = we._strip(geo["title_name"].get(owner_t) or owner_t or "an enemy lord")
            line_def = f"The host of {owner_name} has ravaged the fields and stores of {cname}."
            line_atk = f"Our host in {cname} has lived off the enemy's land and wasted its stores."
            player_lines = []
            if player_cid and holder_map.get(ctid) == player_cid:
                player_lines.append(line_def)
            if player_cid and holder_map.get(owner_t) == player_cid:
                player_lines.append(line_atk)
            for t_line in player_lines:
                tidings.append(t_line)
                if isinstance(fin_state, dict):
                    f_tid = fin_state.setdefault("tidings", [])
                    f_tid.append(t_line)
                    del f_tid[:-6]
                # No toast (2026-10-27): the steward's report is the Word.
                try:
                    from db import word as _word
                    seat = _word.seat_of(conn, player_cid) or ""
                    _word.send_word(conn, facts=[t_line], subjects=[],
                                    origin_id=cid, scope="auto", kind="war_ravage",
                                    bearer=_word.steward_of(conn, seat))
                except Exception as exc:
                    print(f"[econ_war] word of the ravage skipped: {exc}")

            war_id = str(h.get("war_id") or hid)
            mark_key = f"ravage|{war_id}|{cid}"
            if mark_key not in deed_marks:
                deed_marks[mark_key] = int(d_ord)
                actor_cid = str(h.get("commander_cid") or "") or str(holder_map.get(owner_t) or "")
                ctid = geo["county_title"].get(cid) or ""
                victim_cid = str(holder_map.get(ctid) or "")
                if actor_cid:
                    try:
                        from db import deeds
                        deeds.record(
                            conn,
                            "ravage_lands",
                            actor_cid,
                            victim_id=victim_cid,
                            county_id=cid,
                            ref_id=mark_key,
                        )
                    except Exception as exc:
                        print(f"[econ_war] ravage_lands deed skipped ({war_id}, {cid}): {exc}")

        # Hunger check: draw siege camp_food_pd (from supply carts) before starving
        fed_pd = min(need_pd, taken_pd)
        if fed_pd < need_pd and h.get("state") == "besieging" and w:
            wdet = we._det(w.get("detail"))
            wsg = wdet.get("siege") or {}
            camp_pd = int(wsg.get("camp_food_pd") or 0)
            if camp_pd > 0:
                use_pd = min(camp_pd, need_pd - fed_pd)
                wsg["camp_food_pd"], wdet["siege"] = camp_pd - use_pd, wsg
                w["detail"] = json.dumps(wdet)
                conn.execute("MATCH (w:WarNode {id: $id}) SET w.detail = $d", {"id": w["id"], "d": w["detail"]})
                fed_pd += use_pd
        if fed_pd < need_pd:
            short_frac = float(need_pd - fed_pd) / float(max(1, need_pd))
            hrec["hungry_weeks"] = int(hrec.get("hungry_weeks") or 0) + 1
            loss = max(0, min(int(math.ceil(banners * HUNGER_LOSS_RATE * short_frac)), banners - 1)) if banners > 1 else 0
            if loss > 0:
                conn.execute("MATCH (h:HostNode {id: $id}) SET h.banners = h.banners - $l", {"id": hid, "l": loss})
            hungry_hosts.append(hid)
            owner_t = str(h.get("owner_title") or "")
            if player_cid and (holder_map.get(owner_t) == player_cid or str(h.get("commander_cid") or "") == player_cid):
                h_line = f"Your host in {we._strip(geo['county_name'].get(cid) or cid)} is going hungry; stores are bare and men fall away."
                tidings.append(h_line)
                if isinstance(fin_state, dict):
                    f_tid = fin_state.setdefault("tidings", []); f_tid.append(h_line); del f_tid[:-6]
                try:
                    from db import word as _word
                    _word.send_word(conn, facts=[h_line], subjects=[], origin_id=cid, scope="auto",
                                    kind="war_hunger", bearer=_word.steward_of(conn, _word.seat_of(conn, player_cid) or ""))
                except Exception as exc:
                    print(f"[econ_war] word of host hunger skipped: {exc}")
        else:
            hrec["hungry_weeks"] = 0

    return {
        "tidings": tidings,
        "eaten": eaten_by_county,
        "ravaged": ravaged_counties,
        "hungry": hungry_hosts,
        "blockade": list(st["blockade"]),
        "siege_cut": list(st["siege_cut"]),
        "siege_forts": list(st["siege_forts"]),
    }
