"""
knights_api_probe.py — offline probe for `backend/knights_api.py` (Brief K-API).

Operates on a temporary COPY of the active world (never the live DB) and drives
both `/api/knights` and `/api/knights/act` through the router functions:
  1. Payload shape & no numeric skill fields anywhere in the response.
  2. `duty` round-trip (`hall` -> `patrol` -> `escort` -> `hall`) and `knights.sync`
     integer cache alignment.
  3. `let_go` refused when duty != `'hall'`, and accepted when duty == `'hall'`.
  4. `muster` round-trip (`set_muster_ids` and per-knight `rides` flag).
  5. Player has no knight cap (`cap` is None, `room.free` is None, `cost_month` tracks
     roster * RETINUE_WAGE); `let_go` from hall, `send_for` and `squires_of_age` work
     past the old cap, and `send_for` is refused when a hedge knight is already sent for.
  6. `worthy` candidate discovery and `raise` act (`knights_make.raise_worthy`).
"""
import datetime
import os
import re
import shutil
import sys
import tempfile

sys.stdout.reconfigure(encoding="utf-8", errors="replace")

_HERE = os.path.dirname(os.path.abspath(__file__))
_BACKEND = os.path.dirname(_HERE)
if _BACKEND not in sys.path:
    sys.path.insert(0, _BACKEND)

import kuzu  # noqa: E402
import knights_api  # noqa: E402
import war_api  # noqa: E402
from db import finance_engine as fe_mod  # noqa: E402
from db import finance_military as fmil_mod  # noqa: E402
from db import household_generator as hg_mod  # noqa: E402
from db import knights as kn_mod  # noqa: E402
from db import knights_make as km_mod  # noqa: E402
from db import officer_missions as om_mod  # noqa: E402
from db import placeholder_generator as pg_mod  # noqa: E402
from db import schema as schema_mod  # noqa: E402
from db import skills as skills_mod  # noqa: E402
from db import war_engine as we_mod  # noqa: E402
from db import world_paths  # noqa: E402


_SKILL_KEYS = frozenset({
    "martial",
    "stewardship",
    "diplomacy",
    "intrigue",
    "learning",
    "skill",
    "skills",
})


def _copy_world():
    work_root = os.environ.get("SOVEREIGN_PROBE_WORK_DIR") or None
    if work_root:
        os.makedirs(work_root, exist_ok=True)
    tmp = tempfile.mkdtemp(prefix="sov_knights_api_probe_", dir=work_root)
    src = os.environ.get("SOVEREIGN_PROBE_WORLD") or world_paths.db_file()
    if not os.path.exists(src):
        raise SystemExit(f"SKIP: world not found at {src}")
    dst = os.path.join(tmp, os.path.basename(src))
    if os.path.isdir(src):
        shutil.copytree(src, dst)
    else:
        shutil.copy2(src, dst)
        for ext in (".wal", ".lock"):
            if os.path.exists(src + ext):
                shutil.copy2(src + ext, dst + ext)
    return tmp, dst


def _one(conn, q, p=None):
    r = conn.execute(q, p or {})
    return r.get_next() if r.has_next() else None


def _rows(conn, q, p=None):
    r = conn.execute(q, p or {})
    out = []
    while r.has_next():
        out.append(r.get_next())
    return out


def _has_numeric_skill(obj):
    """Return a list of violation descriptions if any skill key or numeric
    band_label appears anywhere inside `obj`."""
    bad = []

    def _walk(node, path):
        if isinstance(node, dict):
            for k, v in node.items():
                cur = f"{path}.{k}" if path else str(k)
                if str(k) in _SKILL_KEYS:
                    bad.append(f"forbidden skill key at {cur}={v!r}")
                if str(k) in ("band_label", "band_word") and isinstance(v, str) and re.search(r"\d", v):
                    bad.append(f"numeric digit in {k} at {cur}={v!r}")
                _walk(v, cur)
        elif isinstance(node, (list, tuple)):
            for idx, item in enumerate(node):
                _walk(item, f"{path}[{idx}]")

    _walk(obj, "")
    return bad


def _mint_test_knight(conn, keep_id, tag, martial=11):
    cid = f"ch_kapi_probe_{tag}"
    existing = _one(conn, "MATCH (c:Character {id: $c}) RETURN c.id", {"c": cid})
    if not existing:
        pg_mod.insert_placeholder_char(
            conn,
            cid,
            f"Sir Probe {tag}",
            datetime.date(1040, 4, 10),
            "Male",
            is_noble=True,
            roles=["Resident", "Household", "Household Knight"],
            visible_traits=["Brave", "Diligent"],
            dynasty="",
        )
    kn_mod._ensure_home_col(conn)
    conn.execute("MATCH (c:Character {id: $c})-[r:LOCATED_IN]->(:LocationNode) DELETE r", {"c": cid})
    conn.execute(
        "MATCH (c:Character {id: $c}), (k:LocationNode {id: $k}) CREATE (c)-[:LOCATED_IN]->(k)",
        {"c": cid, "k": keep_id},
    )
    conn.execute(
        "MATCH (c:Character {id: $c}) SET c.home_id = $k, c.martial = $m, c.is_dead = false",
        {"c": cid, "k": keep_id, "m": int(martial)},
    )
    kn_mod.assign_bed_for(conn, cid, keep_id)
    return cid


def _mint_test_guard(conn, keep_id, tag, martial=12):
    cid = f"ch_kapi_guard_{tag}"
    existing = _one(conn, "MATCH (c:Character {id: $c}) RETURN c.id", {"c": cid})
    if not existing:
        pg_mod.insert_placeholder_char(
            conn,
            cid,
            f"Wat {tag}",
            datetime.date(1042, 6, 12),
            "Male",
            is_noble=False,
            roles=["Resident", "Household", "Guard"],
            visible_traits=["Brave"],
            dynasty="",
        )
    kn_mod._ensure_home_col(conn)
    conn.execute("MATCH (c:Character {id: $c})-[r:LOCATED_IN]->(:LocationNode) DELETE r", {"c": cid})
    conn.execute(
        "MATCH (c:Character {id: $c}), (k:LocationNode {id: $k}) CREATE (c)-[:LOCATED_IN]->(k)",
        {"c": cid, "k": keep_id},
    )
    conn.execute(
        "MATCH (c:Character {id: $c}) SET c.home_id = $k, c.martial = $m, c.is_dead = false",
        {"c": cid, "k": keep_id, "m": int(martial)},
    )
    return cid


def main():
    passed = 0
    failed = 0

    def check(label, cond, detail=""):
        nonlocal passed, failed
        if cond:
            passed += 1
            print(f"  PASS  {label}")
        else:
            failed += 1
            print(f"  FAIL  {label}" + (f" ({detail})" if detail else ""))

    tmp, db_path = _copy_world()
    db = None
    conn = None
    try:
        db = kuzu.Database(db_path)
        conn = kuzu.Connection(db)
        schema_mod.ensure_migrations(conn)
        we_mod.configure(conn)
        skills_mod.ensure_schema(conn)
        hg_mod._ensure_serves_column(conn)
        war_api.configure(conn)
        knights_api.configure(conn)

        pid = kn_mod.player_id(conn)
        check("player exists", bool(pid), f"pid={pid}")
        seat_fort = km_mod._lord_seat_fort(conn, pid)
        keep_id = kn_mod.keep_of_fort(conn, seat_fort) or seat_fort
        marshal_cid = om_mod.seat_holder(conn, pid, "marshal")
        if marshal_cid:
            conn.execute("MATCH (c:Character {id: $c}) SET c.martial = 12", {"c": marshal_cid})

        # ------------------------------------------------------------------
        # 1. GET /api/knights payload shape & no numeric skill fields
        # ------------------------------------------------------------------
        print("\n-- 1. GET /api/knights payload shape & feeling bands --")
        p0 = knights_api.get_knights()
        req_top = {
            "title_id",
            "title_name",
            "cap",
            "count",
            "cost_month",
            "barracks",
            "wage_month",
            "knights",
            "muster_ids",
            "hedge",
            "worthy",
            "squires_of_age",
            "ceremonies",
            "room",
        }
        check(
            "GET /api/knights has all required top-level keys",
            req_top.issubset(set(p0.keys())),
            f"keys={sorted(p0.keys())}",
        )
        title_id = p0["title_id"]
        check("title_id and title_name populated", bool(title_id) and bool(p0["title_name"]))
        check("cap is None (player has no knight cap)", p0["cap"] is None, f"cap={p0.get('cap')!r}")
        exp_cost_0 = sum(
            int(kn_mod.lance_wage(conn, k["cid"]))
            for k in p0["knights"]
            if k.get("duty") != "captive"
        )
        check(
            "cost_month == sum of each non-captive knight's lance_wage",
            int(p0["cost_month"]) == exp_cost_0
            and int(p0["cost_month"]) >= int(p0["count"]) * fmil_mod.RETINUE_WAGE,
            f"cost_month={p0.get('cost_month')}, exp={exp_cost_0}, count={p0.get('count')}",
        )
        check("barracks is bool", isinstance(p0["barracks"], bool))
        check(
            "wage_month is formatted £sd string",
            isinstance(p0["wage_month"], str)
            and any(u in p0["wage_month"] for u in ("£", "s", "d")),
            f"wage_month={p0['wage_month']!r}",
        )
        check(
            "room.free is None (player has no knight cap)",
            isinstance(p0["room"], dict) and p0["room"].get("free") is None,
            f"room={p0.get('room')}",
        )
        check(
            "hedge has sent_for (bool) and detail (str)",
            isinstance(p0["hedge"], dict)
            and isinstance(p0["hedge"].get("sent_for"), bool)
            and isinstance(p0["hedge"].get("detail"), str),
            f"hedge={p0.get('hedge')}",
        )

        # Ensure at least 2 knights on the roster for duty + muster tests
        while len(p0["knights"]) < 2:
            _mint_test_knight(conn, keep_id, f"init_{len(p0['knights'])}", martial=11)
            kn_mod.sync(conn, title_id=title_id)
            p0 = knights_api.get_knights()

        req_k_keys = {
            "cid",
            "name",
            "duty",
            "duty_label",
            "out",
            "recalled",
            "lance_men",
            "band",
            "band_label",
            "band_slug",
            "band_word",
            "judged_by",
            "squire",
            "rides",
            "can_let_go",
            "can_assign",
        }
        k0 = p0["knights"][0]
        check(
            "knight entry has exact required keys (including band_slug, band_word, judged_by, out, recalled, lance_men)",
            set(k0.keys()) == req_k_keys
            and isinstance(k0["out"], bool)
            and isinstance(k0["recalled"], bool)
            and isinstance(k0["lance_men"], int)
            and k0["lance_men"] == kn_mod.lance_men(conn, k0["cid"]),
            f"keys={sorted(k0.keys())}",
        )
        check(
            "knight band/band_slug is in BAND_SLUGS, band_label/band_word is non-empty, judged_by in marshal/self",
            k0["band"] in skills_mod.BAND_SLUGS
            and k0["band_slug"] == k0["band"]
            and isinstance(k0["band_label"], str)
            and bool(k0["band_label"])
            and k0["band_word"] == k0["band_label"]
            and k0["judged_by"] in ("marshal", "self"),
            f"k0={k0}",
        )
        skill_violations = _has_numeric_skill(p0)
        check(
            "no numeric skill fields anywhere in GET /api/knights",
            len(skill_violations) == 0,
            f"violations={skill_violations}",
        )

        # ------------------------------------------------------------------
        # 2. duty round-trip & let_go refused off-hall
        # ------------------------------------------------------------------
        print("\n-- 2. duty round-trip & let_go refused off-hall --")
        target_cid = p0["knights"][0]["cid"]
        r_patrol = knights_api.post_knights_act(
            knights_api.KnightsActBody(action="duty", cid=target_cid, duty="patrol")
        )
        check("POST duty='patrol' returns ok=True", r_patrol.get("ok") is True, str(r_patrol))
        kp = next((k for k in r_patrol["knights"]["knights"] if k["cid"] == target_cid), {})
        check(
            "knight on patrol has duty='patrol', can_let_go=False, can_assign=True, rides=False",
            kp.get("duty") == "patrol"
            and kp.get("duty_label") == "On patrol"
            and kp.get("can_let_go") is False
            and kp.get("can_assign") is True
            and kp.get("rides") is False,
            f"kp={kp}",
        )
        st_after_patrol = fe_mod._load_state(conn)
        mil_entry = (st_after_patrol.get("military") or {}).get(title_id) or {}
        check(
            "knights.sync kept int patrol cache in step",
            int(mil_entry.get("patrol") or 0) == 1 and target_cid in (mil_entry.get("patrol_cids") or []),
            f"mil={mil_entry}",
        )

        r_lg_patrol = knights_api.post_knights_act(
            knights_api.KnightsActBody(action="let_go", cid=target_cid)
        )
        check(
            "POST let_go refused while knight is on patrol",
            r_lg_patrol.get("ok") is False and bool(r_lg_patrol.get("reason")),
            f"res={r_lg_patrol}",
        )
        check(
            "refused let_go keeps knight on roster",
            any(k["cid"] == target_cid for k in r_lg_patrol["knights"]["knights"]),
        )

        r_escort = knights_api.post_knights_act(
            knights_api.KnightsActBody(action="duty", cid=target_cid, duty="escort")
        )
        check("POST duty='escort' returns ok=True", r_escort.get("ok") is True, str(r_escort))
        ke = next((k for k in r_escort["knights"]["knights"] if k["cid"] == target_cid), {})
        check(
            "knight on escort has duty='escort', can_let_go=False",
            ke.get("duty") == "escort" and ke.get("can_let_go") is False,
            f"ke={ke}",
        )
        r_lg_escort = knights_api.post_knights_act(
            knights_api.KnightsActBody(action="let_go", cid=target_cid)
        )
        check(
            "POST let_go refused while knight is on escort",
            r_lg_escort.get("ok") is False and bool(r_lg_escort.get("reason")),
            f"res={r_lg_escort}",
        )

        r_hall = knights_api.post_knights_act(
            knights_api.KnightsActBody(action="duty", cid=target_cid, duty="hall")
        )
        check("POST duty='hall' round-trip returns ok=True", r_hall.get("ok") is True, str(r_hall))
        kh = next((k for k in r_hall["knights"]["knights"] if k["cid"] == target_cid), {})
        check(
            "knight back in hall has duty='hall', can_let_go=True, can_assign=True",
            kh.get("duty") == "hall"
            and kh.get("duty_label") == "In the hall"
            and kh.get("can_let_go") is True
            and kh.get("can_assign") is True,
            f"kh={kh}",
        )

        # ------------------------------------------------------------------
        # 3. muster round-trip
        # ------------------------------------------------------------------
        print("\n-- 3. muster round-trip --")
        hall_cids = [k["cid"] for k in r_hall["knights"]["knights"] if k["duty"] == "hall"]
        check("at least 2 hall knights available for muster test", len(hall_cids) >= 2, f"hall={hall_cids}")
        c_first, c_second = hall_cids[0], hall_cids[1]

        r_m1 = knights_api.post_knights_act(
            knights_api.KnightsActBody(action="muster", muster_ids=[c_first])
        )
        check("POST muster=[c_first] returns ok=True", r_m1.get("ok") is True, str(r_m1))
        check(
            "muster_ids updated to [c_first]",
            r_m1["knights"]["muster_ids"] == [c_first],
            f"muster_ids={r_m1['knights']['muster_ids']}",
        )
        k_first = next((k for k in r_m1["knights"]["knights"] if k["cid"] == c_first), {})
        k_second = next((k for k in r_m1["knights"]["knights"] if k["cid"] == c_second), {})
        check(
            "rides flag reflects muster_ids (first=True, second=False)",
            k_first.get("rides") is True and k_second.get("rides") is False,
            f"first={k_first.get('rides')}, second={k_second.get('rides')}",
        )

        r_m_empty = knights_api.post_knights_act(
            knights_api.KnightsActBody(action="muster", muster_ids=[])
        )
        check(
            "POST muster=[] clears muster_ids",
            r_m_empty.get("ok") is True and r_m_empty["knights"]["muster_ids"] == [],
            f"muster_ids={r_m_empty['knights']['muster_ids']}",
        )

        r_m_all = knights_api.post_knights_act(
            knights_api.KnightsActBody(action="muster", muster_ids=hall_cids)
        )
        check(
            "POST muster=hall_cids restores all hall knights to muster",
            r_m_all.get("ok") is True and set(r_m_all["knights"]["muster_ids"]) == set(hall_cids),
            f"muster_ids={r_m_all['knights']['muster_ids']}",
        )

        # ------------------------------------------------------------------
        # 4. No cap on player roster: let_go from hall, send_for & squires_of_age past old cap
        # ------------------------------------------------------------------
        print("\n-- 4. No cap on player roster: let_go from hall, send_for & squires_of_age past old cap --")
        cur_p = knights_api.get_knights()
        minted_fill = []
        while int(cur_p["count"]) < 8:
            mcid = _mint_test_knight(conn, keep_id, f"fill_{cur_p['count']}", martial=10)
            minted_fill.append(mcid)
            kn_mod.sync(conn, title_id=title_id)
            cur_p = knights_api.get_knights()

        exp_cur_cost = sum(
            int(kn_mod.lance_wage(conn, k["cid"]))
            for k in cur_p["knights"]
            if k.get("duty") != "captive"
        )
        check(
            "roster grows past old Count+barracks cap with cap=None, room.free=None, and accurate cost_month",
            int(cur_p["count"]) >= 8
            and cur_p["cap"] is None
            and cur_p["room"]["free"] is None
            and int(cur_p["cost_month"]) == exp_cur_cost,
            f"count={cur_p['count']}, cap={cur_p['cap']}, room={cur_p['room']}, cost_month={cur_p.get('cost_month')}, exp={exp_cur_cost}",
        )

        # Verify squires_of_age still surfaces an adult squire even when roster is past old cap
        sq_cid = "ch_kapi_squire_of_age"
        pg_mod.insert_placeholder_char(
            conn,
            sq_cid,
            "Squire Robin",
            datetime.date(1046, 3, 15),
            "Male",
            is_noble=True,
            roles=["Resident", "Household", "Squire"],
            visible_traits=["Brave"],
            dynasty="",
        )
        conn.execute(
            "MATCH (c:Character {id: $c}), (k:LocationNode {id: $k}) CREATE (c)-[:LOCATED_IN]->(k)",
            {"c": sq_cid, "k": keep_id},
        )
        conn.execute(
            "MATCH (c:Character {id: $c}) SET c.home_id = $k, c.martial = 10, c.is_dead = false",
            {"c": sq_cid, "k": keep_id},
        )
        p_with_sq = knights_api.get_knights()
        check(
            "squires_of_age still includes adult squire when roster is past old cap",
            any(s.get("cid") == sq_cid for s in (p_with_sq.get("squires_of_age") or [])),
            f"squires_of_age={p_with_sq.get('squires_of_age')}",
        )
        conn.execute("MATCH (c:Character {id: $c}) DETACH DELETE c", {"c": sq_cid})

        # Let go one hall knight while still staying past the old cap (>= 7)
        drop_cid = minted_fill.pop() if minted_fill else cur_p["knights"][-1]["cid"]
        prev_count = int(cur_p["count"])
        prev_cost = int(cur_p["cost_month"])
        drop_wage = int(kn_mod.lance_wage(conn, drop_cid))
        r_lg = knights_api.post_knights_act(
            knights_api.KnightsActBody(action="let_go", cid=drop_cid)
        )
        cur_p = r_lg["knights"]
        exp_after_lg_cost = sum(
            int(kn_mod.lance_wage(conn, k["cid"]))
            for k in cur_p["knights"]
            if k.get("duty") != "captive"
        )
        check(
            f"POST let_go on hall knight {drop_cid} succeeds and updates count & cost_month",
            r_lg.get("ok") is True
            and all(k["cid"] != drop_cid for k in cur_p["knights"])
            and int(cur_p["count"]) == prev_count - 1
            and int(cur_p["cost_month"]) == prev_cost - drop_wage
            and int(cur_p["cost_month"]) == exp_after_lg_cost,
            f"res_ok={r_lg.get('ok')}, count={cur_p.get('count')}, cost_month={cur_p.get('cost_month')}, exp={exp_after_lg_cost}",
        )

        r_sf_ok = knights_api.post_knights_act(knights_api.KnightsActBody(action="send_for"))
        check(
            "POST send_for succeeds past the old cap (no cap refusal)",
            r_sf_ok.get("ok") is True
            and r_sf_ok["knights"]["hedge"]["sent_for"] is True
            and bool(r_sf_ok["knights"]["hedge"]["detail"]),
            f"hedge={r_sf_ok.get('knights', {}).get('hedge')}",
        )

        r_sf_dup = knights_api.post_knights_act(knights_api.KnightsActBody(action="send_for"))
        check(
            "POST send_for refused when a hedge knight is already sent for",
            r_sf_dup.get("ok") is False and bool(r_sf_dup.get("reason")),
            f"res={r_sf_dup}",
        )

        # ------------------------------------------------------------------
        # 5. worthy candidates & raise action
        # ------------------------------------------------------------------
        print("\n-- 5. worthy candidates & raise action --")
        guard_cid = _mint_test_guard(conn, keep_id, "worthy_1", martial=13)
        p_worthy = knights_api.get_knights()
        w_entry = next((w for w in p_worthy["worthy"] if w["cid"] == guard_cid), None)
        check(
            "veteran guard at seat fort appears in worthy with band_slug, band_word & judged_by",
            w_entry is not None
            and w_entry.get("band") == "veteran"
            and w_entry.get("band_slug") == "veteran"
            and w_entry.get("band_word") == "a veteran captain"
            and w_entry.get("judged_by") in ("marshal", "self")
            and isinstance(w_entry.get("band_label"), str)
            and bool(w_entry.get("band_label"))
            and len(_has_numeric_skill(w_entry)) == 0,
            f"w_entry={w_entry}",
        )

        r_raise = knights_api.post_knights_act(
            knights_api.KnightsActBody(action="raise", cid=guard_cid)
        )
        check(
            "POST raise on worthy guard succeeds and removes him from pending worthy list",
            r_raise.get("ok") is True
            and all(w["cid"] != guard_cid for w in r_raise["knights"]["worthy"]),
            f"res_ok={r_raise.get('ok')}",
        )
        r_raise_dup = knights_api.post_knights_act(
            knights_api.KnightsActBody(action="raise", cid=guard_cid)
        )
        check(
            "POST raise refused when called a second time for the same man",
            r_raise_dup.get("ok") is False and bool(r_raise_dup.get("reason")),
            f"res={r_raise_dup}",
        )

        # K6: seasoned cook is NOT in worthy list unless commended by the Marshal
        cook_cid = _mint_test_guard(conn, keep_id, "worthy_cook", martial=12)
        conn.execute(
            "MATCH (c:Character {id: $c}) SET c.roles = $r",
            {"c": cook_cid, "r": ["Resident", "Household", "Cook"]},
        )
        p_cook_pre = knights_api.get_knights()
        check(
            "K6: seasoned cook is NOT in GET /api/knights worthy list",
            all(w["cid"] != cook_cid for w in (p_cook_pre.get("worthy") or [])),
            f"worthy={[w['cid'] for w in (p_cook_pre.get('worthy') or [])]}",
        )
        _d_km, _m_km = km_mod._load_make_state(conn)
        _m_km["commended"] = [cook_cid]
        km_mod._save_make_state(conn, _d_km)
        p_cook_comm = knights_api.get_knights()
        check(
            "K6: Marshal-commended cook IS in GET /api/knights worthy list",
            any(w["cid"] == cook_cid for w in (p_cook_comm.get("worthy") or [])),
            f"worthy={[w['cid'] for w in (p_cook_comm.get('worthy') or [])]}",
        )
        _d_km, _m_km = km_mod._load_make_state(conn)
        _m_km["commended"] = []
        km_mod._save_make_state(conn, _d_km)
        conn.execute("MATCH (c:Character {id: $c}) DETACH DELETE c", {"c": cook_cid})

        # ------------------------------------------------------------------
        # 6. K8: Marshal judgement vs no Marshal ('untried') vs lord knows ('self')
        # ------------------------------------------------------------------
        print("\n-- 6. K8: judged_by ('marshal' | 'none' | 'self') & is_worthy true martial --")
        k8_knight = _mint_test_knight(conn, keep_id, "k8_judge", martial=15)
        k8_guard = _mint_test_guard(conn, keep_id, "k8_worthy_guard", martial=14)
        kn_mod.sync(conn, title_id=title_id)

        p_marshal = knights_api.get_knights()
        kr_marshal = next((k for k in p_marshal["knights"] if k["cid"] == k8_knight), None)
        check(
            "K8: with a good Marshal seated and unknown knight, judged_by=='marshal' and band_slug=='veteran'",
            kr_marshal is not None
            and kr_marshal.get("judged_by") == "marshal"
            and kr_marshal.get("band_slug") == "veteran"
            and kr_marshal.get("band_word") == "a veteran captain",
            f"kr_marshal={kr_marshal}",
        )

        # Unseat the Marshal temporarily -> unknown knight reads ('untried', '', 'none'),
        # while is_worthy STILL includes the true-veteran guard in worthy!
        if marshal_cid:
            conn.execute("MATCH (c:Character {id: $c}) SET c.council_of = ''", {"c": marshal_cid})
        p_no_marshal = knights_api.get_knights()
        kr_none = next((k for k in p_no_marshal["knights"] if k["cid"] == k8_knight), None)
        wr_none = next((w for w in p_no_marshal["worthy"] if w["cid"] == k8_guard), None)
        check(
            "K8: with no Marshal seated and no lord knowledge, knight has band_word=='untried', band_slug=='', judged_by=='none'",
            kr_none is not None
            and kr_none.get("judged_by") == "none"
            and kr_none.get("band_word") == "untried"
            and kr_none.get("band_slug") == "",
            f"kr_none={kr_none}",
        )
        check(
            "K8: worthy list still uses TRUE martial when no Marshal is seated, while its display word is 'untried'",
            wr_none is not None
            and wr_none.get("judged_by") == "none"
            and wr_none.get("band_word") == "untried"
            and wr_none.get("band_slug") == "",
            f"wr_none={wr_none}",
        )

        # Lord learns the knight's martial -> judged_by becomes 'self' and word is exact even with no Marshal or poor Marshal
        skills_mod.learn_skill(conn, pid, k8_knight, "martial", "saw", 600)
        p_self_no_m = knights_api.get_knights()
        kr_self_no_m = next((k for k in p_self_no_m["knights"] if k["cid"] == k8_knight), None)
        if marshal_cid:
            conn.execute(
                "MATCH (c:Character {id: $c}) SET c.council_of = $p, c.martial = 5",
                {"c": marshal_cid, "p": pid},
            )
        p_self_poor_m = knights_api.get_knights()
        kr_self_poor_m = next((k for k in p_self_poor_m["knights"] if k["cid"] == k8_knight), None)
        check(
            "K8: once the lord knows the knight's martial, judged_by=='self' and word is exact with no Marshal or poor Marshal",
            kr_self_no_m is not None
            and kr_self_no_m.get("judged_by") == "self"
            and kr_self_no_m.get("band_slug") == "veteran"
            and kr_self_no_m.get("band_word") == "a veteran captain"
            and kr_self_poor_m is not None
            and kr_self_poor_m.get("judged_by") == "self"
            and kr_self_poor_m.get("band_slug") == "veteran"
            and kr_self_poor_m.get("band_word") == "a veteran captain"
            and len(_has_numeric_skill(p_self_poor_m)) == 0,
            f"no_m={kr_self_no_m} poor_m={kr_self_poor_m}",
        )
        if marshal_cid:
            conn.execute("MATCH (c:Character {id: $c}) SET c.martial = 12", {"c": marshal_cid})
        conn.execute("MATCH (c:Character {id: $c}) DETACH DELETE c", {"c": k8_guard})

    finally:
        if conn is not None:
            try:
                conn.close()
            except Exception:
                pass
        if db is not None:
            try:
                db.close()
            except Exception:
                pass
        shutil.rmtree(tmp, ignore_errors=True)

    print(f"\n== knights_api_probe: {passed} passed, {failed} failed ==")
    if failed:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
