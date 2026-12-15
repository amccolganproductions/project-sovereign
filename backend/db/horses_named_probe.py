"""Offline probe for Named Owned Horses Core (Epic 2.5 Wave 1a — Slice A1).

Covers:
  H1  Starter horse (`ensure_starter_horse`) & bought horse (`trade_engine.buy`) stamping
      (deterministic coat/tint/breed, primary on starter, good_key='riding_horse', Law #10).
  H2  Legacy `riding_horse` blob lazy normalization via `horse_meta` (read-only, deterministic,
      accepts blob dict / JSON str / tuple / row dict).
  H3  `rename_horse` (2-32 sanitized chars, writes ItemNode.name + blob.horse.given_name,
      refuses invalid/unowned) & `set_primary_mount` (marks one primary, clears others,
      governs `available_mounts` ordering) + HTTP routes `/api/stables/rename`, `/api/stables/primary`.
  H4  `hire_horse` + `return_hired_horse` (deposit + daily rate, returnable at any open Stables/Inn,
      both refund and overage cases, coin conservation, hired horse unsellable, HTTP routes).
  H5  `mark_horse_lame` exclusion from `available_mounts`, `mount_status` blocked_reason & recovery.
  H6  Dead-keeper fallback `collect_horse` (OI-933): pays to=None (county folk) instead of stranding.
  H7  `leave_at_port`: stables carried mounts at port Stables AND port_hold when port has no stables/inn.
  H8  Stables bespoke horse commissions (`palfrey`, `courser`, `destrier`): menu, quote, order,
      Law #10 EventNode + ItemNode, speed_mult ordering, and enriched `state_for`.

Run:
    backend/.venv/Scripts/python.exe backend/db/run_probes.py --probe horses_named_probe
"""
import datetime
import json
import os
import shutil
import sys
import tempfile

_HERE = os.path.dirname(os.path.abspath(__file__))
_BACKEND = os.path.dirname(_HERE)
if _BACKEND not in sys.path:
    sys.path.insert(0, _BACKEND)

if not os.environ.get("SOVEREIGN_WORLD_DIR") and not os.environ.get("SOVEREIGN_PROBE_SRC_DB"):
    print("REFUSING to run: SOVEREIGN_WORLD_DIR unset — use run_probes.py.")
    sys.exit(2)
os.environ.setdefault("SOVEREIGN_NO_LLM", "1")

from db import probe_fixtures as pf  # noqa: E402
from db import probe_harness as ph  # noqa: E402

PASSED, FAILED = [], []


def check(name, cond, detail=""):
    (PASSED if cond else FAILED).append(name)
    print(("PASS " if cond else "FAIL ") + name + (f" — {detail}" if detail and not cond else ""))


def run(conn):
    from db import recognition as _rec
    _rec.sees_lord = lambda *a, **k: False

    import trade_api
    from db import commissions as cm
    from db import death_engine, econ, finance_engine as fe, purse, religion, stables as st, trade_engine as te
    from db.placeholder_generator import insert_placeholder_char

    rows = lambda q, p=None: ph.rows(conn, q, p)  # noqa: E731
    one = lambda q, p=None: (r[0] if (r := rows(q, p)) else None)  # noqa: E731

    prow = one("MATCH (c:Character) WHERE 'Player' IN c.roles RETURN c.id ORDER BY c.id LIMIT 1")
    setts = rows("MATCH (l:LocationNode) WHERE l.type IN ['Settlement', 'Village'] "
                 "RETURN l.id, l.type, coalesce(l.name, '') ORDER BY l.id")
    if not prow or len(setts) < 2:
        print("SKIP: world lacks Player or settlements")
        return "SKIP"
    pid = prow[0]
    death_engine.ensure_schema(conn)
    religion.ensure_religions(conn)
    religion.ensure_state_religions(conn)
    religion.ensure_character_faiths(conn)
    econ.ensure_schema(conn)
    fe.ensure_schema(conn)
    trade_api.configure(conn)

    # Ensure player holds a title so ensure_starter_horse works on any world
    if not one("MATCH (c:Character {id: $p})-[:HOLDS_TITLE]->(t:TitleNode) RETURN t.id ORDER BY t.id LIMIT 1", {"p": pid}):
        trow = one("MATCH (t:TitleNode) RETURN t.id ORDER BY t.id LIMIT 1")
        if trow:
            conn.execute("MATCH (c:Character {id: $p}), (t:TitleNode {id: $t}) CREATE (c)-[:HOLDS_TITLE]->(t)",
                         {"p": pid, "t": trow[0]})

    d0 = datetime.date(1066, 5, 10)
    est = econ.load(conn)
    econ.ensure_seeded(conn, st_e := est, d0.toordinal(), d0)
    econ.save(conn, st_e)

    def set_clock(d, minute=720):
        conn.execute("MATCH (g:GameState) SET g.current_date = $d, g.current_time = $t",
                     {"d": d, "t": int(minute)})

    set_clock(d0, 720)
    gold = lambda c: int(one("MATCH (c:Character {id: $c}) RETURN coalesce(c.gold, 0)", {"c": c})[0])  # noqa: E731
    set_gold = lambda c, g: conn.execute("MATCH (c:Character {id: $c}) SET c.gold = $g", {"c": c, "g": int(g)})  # noqa: E731
    owner_of = lambda iid: (r[0] if (r := one("MATCH (c:Character)-[:OWNS_ITEM]->(i:ItemNode {id: $i}) RETURN c.id", {"i": iid})) else None)  # noqa: E731

    def check_item_law10(iid):
        r = one("MATCH (i:ItemNode {id: $i}) RETURN i.id, i.name, i.value, i.bonus, i.blob", {"i": iid})
        return r is not None and all(x is not None for x in r) and all(isinstance(r[k], str) for k in (0, 1, 3, 4))

    def mk_loc(nid, name, ntype, parent, blob=None):
        pf.create_full(conn, "LocationNode", {"id": nid, "name": name, "type": ntype, "blob": json.dumps(blob or {})})
        if parent:
            conn.execute("MATCH (p:LocationNode {id: $p}), (c:LocationNode {id: $c}) CREATE (p)-[:CONTAINS]->(c)",
                         {"p": parent, "c": nid})

    def mk_npc(cid, name, roles, loc, g=0):
        insert_placeholder_char(conn, cid, name, datetime.date(1030, 1, 1), "Male", roles=roles)
        conn.execute("MATCH (c:Character {id: $c}) SET c.gold = $g, c.is_placeholder = false", {"c": cid, "g": int(g)})
        conn.execute("MATCH (c:Character {id: $c}), (l:LocationNode {id: $l}) CREATE (c)-[:LOCATED_IN]->(l)",
                     {"c": cid, "l": loc})
        return cid

    town_a, town_b = setts[0][0], setts[1][0]
    mk_loc("-hn_stb_a", "Oak Stables", "Structure", town_a, {"charter_subcategory": "Stables", "parent_settlement_id": town_a})
    mk_loc("-hn_stb_a_rm", "Stables Yard", "Room", "-hn_stb_a")
    mk_loc("-hn_stb_b", "River Stables", "Structure", town_b, {"charter_subcategory": "Stables", "parent_settlement_id": town_b})
    mk_loc("-hn_stb_b_rm", "Stables Yard", "Room", "-hn_stb_b")
    mk_loc("-hn_house", "Cottage", "Structure", town_a, {"charter_subcategory": "House"})
    mk_loc("-hn_house_rm", "Hall", "Room", "-hn_house")
    mk_loc("-hn_port_bare", "Saltwick Haven", "Village", None, {})
    mk_loc("-hn_port_docks", "Saltwick Docks", "Structure", "-hn_port_bare", {"charter_subcategory": "Docks"})
    mk_loc("-hn_port_full", "Harbourton", "Settlement", None, {})
    mk_loc("-hn_port_stb", "Quay Stables", "Structure", "-hn_port_full", {"charter_subcategory": "Stables"})
    mk_loc("-hn_port_stb_rm", "Quay Stalls", "Room", "-hn_port_stb")

    m_a = mk_npc("hn_master_a", "Osric Ostler", ["Resident", "Stablemaster"], "-hn_stb_a_rm", g=0)
    m_b = mk_npc("hn_master_b", "Bram Groom", ["Resident", "Stablemaster"], "-hn_stb_b_rm", g=0)
    m_p = mk_npc("hn_master_p", "Piers Quayman", ["Resident", "Stablemaster"], "-hn_port_stb_rm", g=0)

    # Pick an open non-holy day for our stablemasters
    for off in range(10):
        set_clock(d0 + datetime.timedelta(days=off), 720)
        if st.open_place(conn, "-hn_stb_a_rm")[0] and st.open_place(conn, "-hn_stb_b_rm")[0]:
            d0 = d0 + datetime.timedelta(days=off)
            break

    spot = {"loc": "-hn_stb_a_rm"}
    orig_live = trade_api._live_locations
    trade_api._live_locations = lambda: {pid: spot["loc"]}
    try:
        # Clear any pre-existing horses so counts are deterministic
        for h in st.horses_of(conn, pid) + st.livery_of(conn, pid):
            conn.execute("MATCH (i:ItemNode {id: $i}) DETACH DELETE i", {"i": h["item_id"]})
        fst = fe._load_state(conn)
        (fst.get("starter_horse_granted") or {}).pop(pid, None)
        fe._save_state(conn, fst)
        set_gold(pid, 10000)

        # ---- H1: Starter & bought horse stamping ------------------------------------------------
        ms_empty = st.mount_status(conn, pid, d0.toordinal())
        check("H1a mount_status blocks with reason when no horses owned",
              not ms_empty["available"] and ms_empty["primary"] is None and "no horse" in ms_empty["blocked_reason"].lower(),
              str(ms_empty))

        sr = st.ensure_starter_horse(conn, pid)
        starter_id = sr["item_id"]
        srow = one("MATCH (i:ItemNode {id: $i}) RETURN i.name, i.blob", {"i": starter_id})
        sblob = json.loads(srow[1]) if srow else {}
        sh = sblob.get("horse") or {}
        check("H1b ensure_starter_horse stamps deterministic horse blob with primary=True & Law #10 clean",
              sr["ok"] and sr["seeded"] and check_item_law10(starter_id)
              and sblob.get("good_key") == "riding_horse" and sh.get("breed") == "rouncy"
              and sh.get("coat") in st.COATS and 0.94 <= float(sh.get("tint", 0)) <= 1.06
              and float(sh.get("speed_mult", 0)) == 1.0 and sh.get("primary") is True,
              str(sblob))

        ctxt = te.shop_of(conn, "-hn_stb_a")
        ctxt["shop"].setdefault("stock", {})["riding_horse"] = 3
        ctxt["shop"]["till"] = 5000
        ctxt["blob"]["shop"] = ctxt["shop"]
        te._save_blob(conn, "-hn_stb_a", ctxt["blob"])
        br = te.buy(conn, pid, "-hn_stb_a", "riding_horse")
        bought_id = br.get("item_id")
        bblob = json.loads(one("MATCH (i:ItemNode {id: $i}) RETURN i.blob", {"i": bought_id})[0])
        bh = bblob.get("horse") or {}
        check("H1c bought riding_horse gets stamped via _mint_bought_item (Law #10, primary=False since starter is primary)",
              br.get("ok") and check_item_law10(bought_id) and bblob.get("good_key") == "riding_horse"
              and bh.get("breed") == "rouncy" and bh.get("coat") in st.COATS and bh.get("primary") is False,
              str(bblob))

        # ---- H2: Legacy lazy normalization ------------------------------------------------------
        legacy_blob = {"good_key": "riding_horse", "prov": {}}
        m1 = st.horse_meta(legacy_blob, "item_legacy_42", name="Old Nag", today_ord=d0.toordinal())
        m2 = st.horse_meta(json.dumps(legacy_blob), "item_legacy_42", name="Old Nag", today_ord=d0.toordinal())
        m3 = st.horse_meta(("item_legacy_42", "Old Nag", json.dumps(legacy_blob)), today_ord=d0.toordinal())
        req_keys = {"item_id", "name", "given_name", "breed", "breed_label", "coat", "tint",
                    "speed_mult", "lame_until_day", "is_lame", "primary", "hired", "stabled",
                    "stable_sid", "stable_town"}
        check("H2a legacy riding_horse lazily normalizes deterministically without mutating input blob",
              "horse" not in legacy_blob and req_keys <= set(m1) and m1 == m2 == m3
              and m1["breed"] == "rouncy" and m1["breed_label"] == "Rouncy"
              and m1["coat"] in st.COATS and m1["speed_mult"] == 1.0 and not m1["is_lame"] and not m1["stabled"],
              str((m1, legacy_blob)))

        # stamp_horse_blob preserves existing fields
        kept = st.stamp_horse_blob({"good_key": "riding_horse", "horse": {"breed": "courser", "coat": "black",
                                    "tint": 1.01, "speed_mult": 1.18, "lame_until_day": 999, "primary": True,
                                    "given_name": "Raven", "hired": None}}, "item_x")
        check("H2b stamp_horse_blob preserves existing horse fields when re-stamped with defaults",
              kept["horse"]["breed"] == "courser" and kept["horse"]["coat"] == "black"
              and kept["horse"]["given_name"] == "Raven" and kept["horse"]["primary"] is True
              and kept["horse"]["lame_until_day"] == 999, str(kept))

        # ---- H3: Rename & Primary mount (+ HTTP endpoints) --------------------------------------
        bad_short = st.rename_horse(conn, pid, starter_id, "X")
        bad_long = st.rename_horse(conn, pid, starter_id, "A" * 33)
        bad_sym = st.rename_horse(conn, pid, starter_id, "   ---   ")
        rn = trade_api.post_stables_rename(trade_api.StableRenameBody(item_id=starter_id, name="  Bayard\t the\nBold "))
        rrow = one("MATCH (i:ItemNode {id: $i}) RETURN i.name, i.blob", {"i": starter_id})
        rblob = json.loads(rrow[1])
        check("H3a rename sanitizes 2-32 chars, rejects bad names, writes ItemNode.name + blob.horse.given_name",
              not bad_short["ok"] and not bad_long["ok"] and not bad_sym["ok"]
              and rn["ok"] and rn["name"] == "Bayard the Bold" and rrow[0] == "Bayard the Bold"
              and rblob["horse"]["given_name"] == "Bayard the Bold", str((rn, rrow)))

        pm = trade_api.post_stables_primary(trade_api.StableBody(item_id=bought_id))
        avail_after_pm = st.available_mounts(conn, pid, d0.toordinal())
        check("H3b set_primary_mount switches primary exclusively and leads available_mounts ordering",
              pm["ok"] and avail_after_pm[0]["item_id"] == bought_id and avail_after_pm[0]["primary"] is True
              and sum(1 for h in avail_after_pm if h["primary"]) == 1, str(avail_after_pm))

        # ---- H4: Hire & Return hired horse (refund + overage + unsellable + HTTP) ---------------
        spot["loc"] = "-hn_house_rm"
        hire_out = trade_api.post_stables_hire()
        spot["loc"] = "-hn_stb_a_rm"
        c0, mb0 = gold(pid) + gold(m_a) + gold(m_b), gold(m_b)
        hr = trade_api.post_stables_hire()
        hired_id = hr.get("item_id")
        sell_try = te.sell(conn, pid, "-hn_stb_a", hired_id)
        set_clock(d0 + datetime.timedelta(days=3), 720)
        spot["loc"] = "-hn_stb_b_rm"       # return at a DIFFERENT stables!
        ret = trade_api.post_stables_return_hired(trade_api.StableBody(item_id=hired_id))
        c1 = gold(pid) + gold(m_a) + gold(m_b)
        check("H4a hire refuses away from stables; deposit 60d, Law #10 clean, unsellable, return at other stables refunds 36d & pays 24d (coin conserved)",
              not hire_out["ok"] and hr["ok"] and hr["paid"] == st.HIRE_DEPOSIT_D
              and not sell_try["ok"] and "hired" in sell_try["reason"].lower()
              and ret["ok"] and ret["days"] == 3 and ret["fee"] == 24 and ret["refund"] == 36
              and ret["paid"] == 0 and gold(m_b) == mb0 + 24 and c1 == c0 and owner_of(hired_id) is None,
              str((hr, sell_try, ret, c0, c1, mb0, gold(m_b))))

        # Overage case: 10 days -> fee 80d > 60d deposit -> 20d extra owed
        c0_ov, ma0 = gold(pid) + gold(m_a) + gold(m_b), gold(m_a)
        hr2 = st.hire_horse(conn, pid, "-hn_stb_b_rm", today_ord=d0.toordinal())
        hired2 = hr2["item_id"]
        check("H4b hired horse ItemNode passes Law #10 non-null string checks", check_item_law10(hired2))
        ret_ov = st.return_hired_horse(conn, pid, hired2, "-hn_stb_a_rm", today_ord=d0.toordinal() + 10)
        c1_ov = gold(pid) + gold(m_a) + gold(m_b)
        check("H4c hired horse overage (10d = 80d > 60d deposit) charges 20d extra, pays keeper 80d, conserves coin",
              ret_ov["ok"] and ret_ov["days"] == 10 and ret_ov["fee"] == 80 and ret_ov["refund"] == 0
              and ret_ov["paid"] == 20 and gold(m_a) == ma0 + 80 and c1_ov == c0_ov,
              str((ret_ov, c0_ov, c1_ov, ma0, gold(m_a))))
        set_clock(d0, 720)

        # ---- H5: mark_horse_lame & mount_status -------------------------------------------------
        t_day = d0.toordinal()
        ok_l1 = st.mark_horse_lame(conn, bought_id, t_day + 3)
        avail_1 = st.available_mounts(conn, pid, t_day)
        st.mark_horse_lame(conn, starter_id, t_day + 2)
        ms_lame = st.mount_status(conn, pid, t_day)
        avail_rec = st.available_mounts(conn, pid, t_day + 3)
        check("H5 mark_horse_lame excludes lame mounts, populates blocked_reason, recovers at lame_until_day",
              ok_l1 and [m["item_id"] for m in avail_1] == [starter_id]
              and not ms_lame["available"] and len(ms_lame["lame"]) == 2
              and "lame until" in ms_lame["blocked_reason"].lower() and len(avail_rec) == 2,
              str((avail_1, ms_lame["blocked_reason"], len(avail_rec))))
        st.mark_horse_lame(conn, bought_id, 0)
        st.mark_horse_lame(conn, starter_id, 0)

        # ---- H6: Dead-keeper fallback collect (OI-933) ------------------------------------------
        st.stable_horse(conn, pid, "-hn_stb_a_rm", starter_id)
        set_clock(d0 + datetime.timedelta(days=4), 720)  # 3 extra nights -> 12d owed
        conn.execute("MATCH (c:Character {id: $c}) SET c.is_dead = true", {"c": m_a})
        g_pre, m_pre = gold(pid), gold(m_a)
        stb_dead = st.stable_horse(conn, pid, "-hn_stb_a_rm", bought_id)
        col_dead = st.collect_horse(conn, pid, "-hn_stb_a_rm", starter_id)
        check("H6 dead keeper still refuses stable_horse, while collect_horse succeeds via to=None fallback (OI-933)",
              not stb_dead["ok"] and col_dead["ok"] and col_dead["nights"] == 3 and col_dead["paid"] == 12
              and gold(pid) == g_pre - 12 and gold(m_a) == m_pre and owner_of(starter_id) == pid,
              str((stb_dead, col_dead, g_pre, gold(pid))))
        conn.execute("MATCH (c:Character {id: $c}) SET c.is_dead = false", {"c": m_a})
        set_clock(d0, 720)

        # ---- H7: leave_at_port (both with Stables and bare port) --------------------------------
        left_full = st.leave_at_port(conn, pid, "-hn_port_full", today_ord=d0.toordinal())
        ms_port = st.mount_status(conn, pid, d0.toordinal())
        check("H7a leave_at_port stables all carried mounts at port Stables so 0 horses cross water",
              len(left_full) == 2 and not ms_port["available"] and len(ms_port["stabled"]) == 2
              and owner_of(starter_id) == m_p and "Harbourton" in ms_port["blocked_reason"],
              str((left_full, ms_port["blocked_reason"])))
        # Collect them back from Quay Stables
        col_p1 = st.collect_horse(conn, pid, "-hn_port_stb_rm", starter_id)
        col_p2 = st.collect_horse(conn, pid, "-hn_port_stb_rm", bought_id)
        check("H7b port-stabled mounts can be collected cleanly on return",
              col_p1["ok"] and col_p2["ok"] and len(st.available_mounts(conn, pid, d0.toordinal())) == 2)

        left_bare = st.leave_at_port(conn, pid, "-hn_port_docks", today_ord=d0.toordinal())
        ms_bare = st.mount_status(conn, pid, d0.toordinal())
        check("H7c bare port with no Stables/Inn still holds mounts at port (port_hold) so 0 horses cross water",
              len(left_bare) == 2 and not ms_bare["available"] and len(ms_bare["stabled"]) == 2
              and all(h["stable_town"] == "Saltwick Haven" for h in left_bare)
              and "Saltwick Haven" in ms_bare["blocked_reason"], str((left_bare, ms_bare["blocked_reason"])))
        # Clean up port-held horses back to carried for commission ordering test
        for iid in (starter_id, bought_id):
            b = json.loads(one("MATCH (i:ItemNode {id: $i}) RETURN i.blob", {"i": iid})[0])
            b.pop("livery", None)
            conn.execute("MATCH (i:ItemNode {id: $i}) SET i.blob = $b", {"i": iid, "b": json.dumps(b)})
            conn.execute("MATCH (c:Character {id: $p}), (i:ItemNode {id: $i}) CREATE (c)-[:OWNS_ITEM]->(i)",
                         {"p": pid, "i": iid})

        # ---- H8: Stables breed commissions & enriched state_for ---------------------------------
        cv = te.counter_view(conn, pid, "-hn_stb_a")
        mn = cv.get("commission") or {}
        kinds = {k["g"]: k for k in (mn.get("kinds") or ())}
        check("H8a Stables counter_view offers horse commission menu (palfrey/courser/destrier)",
              cv.get("ok") and mn.get("horse") is True and set(kinds) == {"palfrey", "courser", "destrier"}
              and kinds["palfrey"]["price"] == 420 and kinds["courser"]["price"] == 660
              and kinds["destrier"]["price"] == 960 and kinds["courser"]["speed_mult"] == 1.18,
              str(mn)[:300])

        bad_br = cm.commission(conn, pid, "-hn_stb_a", {"g": "rouncy"})
        q_co = cm.commission(conn, pid, "-hn_stb_a", {"g": "courser"}, quote=True)
        ord_co = cm.commission(conn, pid, "-hn_stb_a", {"g": "courser"})
        ev_row = one("MATCH (e:EventNode {id: $i}) RETURN e.id, e.description, e.type, e.fort_id, e.room_id, "
                     "e.room_name, e.subject_id, e.target_id, e.thread_id, e.template_key, e.state, e.detail, "
                     "e.created_date", {"i": ord_co.get("order_id", "")})
        check("H8b Stables commission refuses rouncy, quotes without moving, creates Law-#10-clean EventNode",
              not bad_br["ok"] and q_co["ok"] and q_co.get("quote") and ord_co["ok"]
              and ord_co["price"] == 660 and ord_co["paid"] == 330
              and ev_row is not None and all(x is not None for x in ev_row), str((bad_br, ord_co, ev_row)))

        set_clock(datetime.date.fromordinal(ord_co["due_day"]), 720)
        got_co = cm.collect(conn, pid, "-hn_stb_a", ord_co["order_id"])
        cid_co = got_co.get("item_id") or ""
        cblob = json.loads(one("MATCH (i:ItemNode {id: $i}) RETURN i.blob", {"i": cid_co})[0]) if cid_co else {}
        check("H8c collecting courser commission mints Law-#10-clean ItemNode with breed='courser' & speed_mult=1.18",
              got_co.get("ok") and got_co.get("kind") == "horse" and check_item_law10(cid_co)
              and cblob.get("good_key") == "riding_horse" and (cblob.get("horse") or {}).get("breed") == "courser"
              and float((cblob.get("horse") or {}).get("speed_mult", 0)) == 1.18
              and owner_of(cid_co) == pid, str((got_co, cblob)))

        # Non-primary speed_mult sorting: primary bought_id (1.0) first, then courser (1.18) before starter (1.0)
        avail_spd = st.available_mounts(conn, pid, ord_co["due_day"])
        check("H8d available_mounts sorts primary desc, then speed_mult desc, then item_id asc",
              [m["item_id"] for m in avail_spd] == [bought_id, cid_co, starter_id],
              str([(m["item_id"], m["primary"], m["speed_mult"]) for m in avail_spd]))

        # state_for enriches horses/kept/elsewhere with horse_meta
        st.stable_horse(conn, pid, "-hn_stb_a_rm", starter_id)
        sv = st.state_for(conn, pid, "-hn_stb_a_rm")
        check("H8e state_for enriches horses and kept with horse_meta fields + hire rates",
              sv["here"] and sv["hire_deposit"] == st.HIRE_DEPOSIT_D and sv["hire_rate"] == st.HIRE_RATE_D
              and all(req_keys <= set(h) for h in sv["horses"])
              and all(req_keys <= set(k) for k in sv["kept"])
              and any(k["item_id"] == starter_id and k["given_name"] == "Bayard the Bold" for k in sv["kept"]),
              str(sv)[:400])

        # ---- H9: Polish — stabled_in_place, free_home_return, port cap, reclaim_home, Docks hire -
        set_clock(datetime.date.fromordinal(ord_co["due_day"] + 4), 720)  # 3 extra nights -> 12d
        sip_a = st.stabled_in_place(conn, pid, town_a, ord_co["due_day"] + 4)
        sip_rm = st.stabled_in_place(conn, pid, "-hn_house_rm", ord_co["due_day"] + 4)
        sip_b = st.stabled_in_place(conn, pid, town_b, ord_co["due_day"] + 4)
        check("H9a stabled_in_place matches town/room with collect_cost_d & sid, excludes other towns",
              [h["item_id"] for h in sip_a] == [starter_id] and sip_a[0]["collect_cost_d"] == 12
              and sip_a[0]["sid"] == "-hn_stb_a" and [h["item_id"] for h in sip_rm] == [starter_id]
              and sip_b == [], str((sip_a, sip_b)))
        st.collect_horse(conn, pid, "-hn_stb_a_rm", starter_id)

        # Foreign port livery cap: 30 days later -> capped at PORT_LIVERY_CAP_DAYS (14 * 4 = 56d)
        day_cap0 = ord_co["due_day"] + 4
        set_clock(datetime.date.fromordinal(day_cap0), 720)
        st.leave_at_port(conn, pid, "-hn_port_full", today_ord=day_cap0, free_home_return=False)
        day_cap1 = day_cap0 + 30
        set_clock(datetime.date.fromordinal(day_cap1), 720)
        sip_cap = st.stabled_in_place(conn, pid, "-hn_port_full", day_cap1)
        g_cap0 = gold(pid)
        col_cap = st.collect_horse(conn, pid, "-hn_port_stb_rm", starter_id)
        check("H9b foreign port livery caps accrued fee at PORT_LIVERY_CAP_DAYS (14d = 56d, not 116d)",
              all(h["collect_cost_d"] == st.PORT_LIVERY_CAP_DAYS * st.STABLE_PENCE for h in sip_cap)
              and col_cap["ok"] and col_cap["nights"] == st.PORT_LIVERY_CAP_DAYS
              and col_cap["paid"] == st.PORT_LIVERY_CAP_DAYS * st.STABLE_PENCE
              and gold(pid) == g_cap0 - st.PORT_LIVERY_CAP_DAYS * st.STABLE_PENCE,
              str((sip_cap, col_cap)))
        for h in st.livery_of(conn, pid, day_cap1):
            st.collect_horse(conn, pid, "-hn_port_stb_rm", h["item_id"])

        # Own-county free_home_return + reclaim_home_horses
        from db import sites
        held_cs = sites.counties_held(conn, pid)
        if not held_cs:
            mk_loc("-hn_home_county", "Home Shire", "County", None, {})
            pf.create_full(conn, "TitleNode", {"id": "title_hn_home", "name": "County of Home Shire", "tier": "Count", "gold": 0})
            conn.execute("MATCH (c:Character {id: $p}), (t:TitleNode {id: 'title_hn_home'}) CREATE (c)-[:HOLDS_TITLE]->(t)", {"p": pid})
            conn.execute("MATCH (t:TitleNode {id: 'title_hn_home'}), (l:LocationNode {id: '-hn_home_county'}) CREATE (t)-[:CAPITAL_LOCATION]->(l)")
            held_cs = ["-hn_home_county"]
        home_c = held_cs[0]
        mk_loc("-hn_home_keep", "Home Keep", "Fortification", home_c, {})
        mk_loc("-hn_home_hall", "Home Hall", "Room", "-hn_home_keep", {})
        mk_loc("-hn_foreign_county", "Foreign Shire", "County", None, {})
        mk_loc("-hn_foreign_town", "Foreign Port", "Settlement", "-hn_foreign_county", {})
        st.leave_at_port(conn, pid, "-hn_port_full", today_ord=day_cap1, free_home_return=True)
        set_clock(datetime.date.fromordinal(day_cap1 + 30), 720)
        sip_free = st.stabled_in_place(conn, pid, "-hn_port_full", day_cap1 + 30)
        rec_foreign = st.reclaim_home_horses(conn, pid, "-hn_foreign_town")
        g_rec0 = gold(pid)
        rec_home = st.reclaim_home_horses(conn, pid, "-hn_home_hall")
        check("H9c free_home_return sets 0d fee; reclaim_home_horses is no-op abroad and returns all mounts at 0d in own county/keep",
              len(sip_free) >= 1 and all(h["collect_cost_d"] == 0 for h in sip_free)
              and rec_foreign == [] and len(rec_home) == len(sip_free)
              and gold(pid) == g_rec0 and len(st.livery_of(conn, pid)) == 0
              and len(st.available_mounts(conn, pid, day_cap1 + 30)) == len(sip_free),
              str((len(sip_free), len(rec_foreign), len(rec_home))))

        # Small-port Docks fallback hiring (when port has neither Stables nor Inn)
        mk_loc("-hn_port_full_docks", "Harbourton Docks", "Structure", "-hn_port_full", {"charter_subcategory": "Docks"})
        dh_refused = st.hire_horse(conn, pid, "-hn_port_full_docks", today_ord=day_cap1 + 30)
        g_dh0 = gold(pid)
        dh_ok = st.hire_horse(conn, pid, "-hn_port_docks", today_ord=day_cap1 + 30)
        dh_iid = dh_ok.get("item_id") or ""
        dh_l10 = check_item_law10(dh_iid)
        dh_ret = st.return_hired_horse(conn, pid, dh_iid, "-hn_port_bare", today_ord=day_cap1 + 32)
        check("H9d small-port Docks hires basic rouncy when no Stables/Inn exist (Law #10 clean, returnable), refused if port has Stables",
              not dh_refused["ok"] and dh_ok["ok"] and dh_ok["keeper"] is None and dh_l10
              and owner_of(dh_iid) is None and dh_ret["ok"] and dh_ret["days"] == 2
              and dh_ret["fee"] == 16 and dh_ret["refund"] == 44
              and gold(pid) == g_dh0 - 16, str((dh_refused, dh_ok, dh_l10, dh_ret, g_dh0, gold(pid))))

        sv_docks = st.state_for(conn, pid, "-hn_port_docks")
        sv_full_docks = st.state_for(conn, pid, "-hn_port_full_docks")
        sv_stb = st.state_for(conn, pid, "-hn_stb_a_rm")
        check("H9e state_for falls back to small-port Docks (here=True, open=True, kind='docks', can_stable=False, can_hire=True); port with Stables stays here=False; real Stables sets can_stable=True & can_hire=True",
              sv_docks.get("here") is True and sv_docks.get("open") is True
              and sv_docks.get("kind") == "docks" and sv_docks.get("can_stable") is False
              and sv_docks.get("can_hire") is True and sv_docks.get("can_collect") is True
              and sv_docks.get("hire_deposit") == st.HIRE_DEPOSIT_D
              and sv_full_docks == {"here": False}
              and sv_stb.get("here") is True and sv_stb.get("can_stable") is True
              and sv_stb.get("can_hire") is True,
              str((sv_docks, sv_full_docks, {k: sv_stb.get(k) for k in ("here", "open", "can_stable", "can_hire")})))
    finally:
        trade_api._live_locations = orig_live


def main():
    work = tempfile.mkdtemp(prefix="horses_named_probe_", dir=os.environ.get("SOVEREIGN_PROBE_WORK_DIR") or None)
    db = conn = None
    try:
        src = ph.resolve_src_db()
        if not os.path.exists(src):
            check("source world exists", False, f"no world at {src}")
        else:
            db, conn = ph.open_world(ph.fresh_world(work, src, "horses_named_probe"))
            ph.assert_single_identity()
            if run(conn) == "SKIP":
                return 0
    except Exception as exc:
        import traceback
        traceback.print_exc()
        check("probe ran without crashing", False, str(exc))
    finally:
        if db is not None:
            ph.close_world(db, conn)
        shutil.rmtree(work, ignore_errors=True)

    print(f"\n{len(PASSED)} passed, {len(FAILED)} failed")
    if FAILED:
        print("FAILED:")
        for f in FAILED:
            print(f"  {f}")
    return 1 if FAILED else 0


if __name__ == "__main__":
    sys.exit(main())
