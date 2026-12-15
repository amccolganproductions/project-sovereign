"""
rulers_fog_probe.py — W7d verification probe for ruler and war fog in
rulers_api (build_index, build_sheet) and player_api (player_realms).

Checks:
  (a) a far title whose holder the lord has no KNOWS_NAME of comes back with
      holder.known False and empty name/id in build_index, build_sheet (with
      no age/gender and family=None), and player_realms; after a KNOWS_NAME
      edge is written via name_knowledge.ensure_knows_name, it comes back
      named with holder.known True;
  (b) the player's own title and his liege are always named;
  (c) a war between two far realms (UNKNOWN tier): at_war is False on
      build_index and absent from build_sheet's wars; after
      war_deeds.ensure_declaration + deeds.learn(conn, pid,
      war_deeds.deed_id_of(war_id), 'told', ...), at_war is True and the war
      appears in build_sheet's wars;
  (d) tier gates are unchanged: a sheet at UNKNOWN tier still hides
      army and wealth.

    backend\\.venv\\Scripts\\python.exe backend\\db\\rulers_fog_probe.py
"""
import json
import os
import sys
import tempfile

_BACKEND = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
if _BACKEND not in sys.path:
    sys.path.insert(0, _BACKEND)
os.environ.setdefault("SOVEREIGN_NO_LLM", "1")

from db import probe_harness as ph  # noqa: E402

PASSED = []
FAILED = []


def check(name, cond, detail=""):
    (PASSED if cond else FAILED).append(name)
    print(("PASS " if cond else "FAIL ") + name
          + (f"  [{detail}]" if detail and not cond else ""), flush=True)


def run():
    from db import (
        deeds,
        drama_engine as de,
        name_knowledge as nk,
        post_engine as pe,
        realm_knowledge as rk,
        war_deeds,
        war_engine as we,
    )
    import player_api
    import rulers_api

    src = ph.resolve_src_db(_BACKEND)
    base = os.environ.get("SOVEREIGN_PROBE_WORK_DIR") or tempfile.mkdtemp(
        prefix="rulers_fog_probe_")
    print(f"source world: {src}")
    db = conn = None
    try:
        dst = ph.fresh_world(os.path.join(base, "rulers_fog_tmp"), src, "rulersfog")
        db, conn = ph.open_world(dst)
        player_api._conn = conn
        rulers_api.configure(conn)
        ph.wire(conn)
        de.ensure_schema(conn)
        pe.ensure_schema(conn)
        rk.ensure_schema(conn)
        deeds.configure(conn)
        we.configure(conn)

        pid, seat = ph.world_ids(conn)
        check("world: player and seat present", bool(pid and seat))
        if not pid or not seat:
            return
        today = ph.rows(conn, "MATCH (g:GameState) RETURN g.current_date")[0][0]
        day_ord = today.toordinal()
        now_min = 10 * 60
        ph.set_clock(conn, now_min)

        conn.execute("MATCH (w:WarNode) DETACH DELETE w")
        conn.execute("MATCH (g:GameState) SET g.knowledge_state = ''")
        rk.invalidate()

        sv = rk.Survey(conn, pid)
        mine = sorted(sv.held.get(pid) or [])
        serves = set()
        for t in mine:
            serves.update(sv.chain_up(t))

        # Pick two distinct far realm tops at UNKNOWN tier with living holders
        far_tops = []
        seen_holders = {pid}
        for tid in sorted(sv.tier_name):
            top = sv.realm_top(tid)
            if top != tid or top in mine or top in serves:
                continue
            if sv.tier(top) != rk.UNKNOWN:
                continue
            cid = sv.holder.get(top)
            if not cid or cid in seen_holders:
                continue
            seen_holders.add(cid)
            far_tops.append((top, cid))
            if len(far_tops) >= 2:
                break
        if len(far_tops) < 2:
            for tid in sorted(sv.tier_name):
                if tid in mine or tid in serves or sv.tier(tid) != rk.UNKNOWN:
                    continue
                top = sv.realm_top(tid)
                if sv.tier(top) != rk.UNKNOWN or top in mine or top in serves:
                    continue
                cid = sv.holder.get(tid)
                if not cid or cid in seen_holders:
                    continue
                seen_holders.add(cid)
                far_tops.append((tid, cid))
                if len(far_tops) >= 2:
                    break

        check("world: two far UNKNOWN-tier titles with holders",
              len(far_tops) >= 2, str(far_tops))
        if len(far_tops) < 2:
            return

        (far_tid, far_cid), (far_b_tid, far_b_cid) = far_tops[0], far_tops[1]

        # --- (a) Unknown holder masked in build_index, build_sheet, player_realms
        conn.execute(
            "MATCH (:Character {id: $p})-[r:KNOWS_NAME]->(:Character {id: $c}) "
            "DELETE r",
            {"p": pid, "c": far_cid})

        idx0 = rulers_api.build_index(conn)
        row0 = next((r for r in idx0["titles"] if r["id"] == far_tid), None)
        check("(a) build_index masks unknown holder (known=False, id='', name='')",
              row0 is not None and row0["holder"] is not None
              and row0["holder"].get("known") is False
              and row0["holder"].get("id") == ""
              and row0["holder"].get("name") == ""
              and row0["holder"].get("portrait_url") == "",
              str(row0 and row0.get("holder")))

        sh0 = rulers_api.build_sheet(conn, far_tid)
        check("(a) build_sheet masks unknown holder and omits age/gender/family",
              sh0["holder"] is not None
              and sh0["holder"].get("known") is False
              and sh0["holder"].get("id") == ""
              and sh0["holder"].get("name") == ""
              and "age" not in sh0["holder"]
              and "gender" not in sh0["holder"]
              and sh0["family"] is None,
              str((sh0.get("holder"), sh0.get("family"))))

        pr0 = player_api.player_realms()
        prow0 = next((r for r in pr0["realms"] if r["id"] == far_tid), None)
        check("(a) player_realms masks unknown holder (known=False, id='', name='')",
              prow0 is not None and prow0["holder"] is not None
              and prow0["holder"].get("known") is False
              and prow0["holder"].get("id") == ""
              and prow0["holder"].get("name") == "",
              str(prow0 and prow0.get("holder")))

        # Write KNOWS_NAME edge and verify holder is now named everywhere
        nk.ensure_knows_name(conn, pid, far_cid, "spoken", now_min)

        idx1 = rulers_api.build_index(conn)
        row1 = next((r for r in idx1["titles"] if r["id"] == far_tid), None)
        check("(a) build_index reveals holder once KNOWS_NAME is written",
              row1 is not None and row1["holder"] is not None
              and row1["holder"].get("known") is True
              and row1["holder"].get("id") == far_cid
              and bool(row1["holder"].get("name")),
              str(row1 and row1.get("holder")))

        sh1 = rulers_api.build_sheet(conn, far_tid)
        check("(a) build_sheet reveals holder once KNOWS_NAME is written",
              sh1["holder"] is not None
              and sh1["holder"].get("known") is True
              and sh1["holder"].get("id") == far_cid
              and bool(sh1["holder"].get("name")),
              str(sh1.get("holder")))

        pr1 = player_api.player_realms()
        prow1 = next((r for r in pr1["realms"] if r["id"] == far_tid), None)
        check("(a) player_realms reveals holder once KNOWS_NAME is written",
              prow1 is not None and prow1["holder"] is not None
              and prow1["holder"].get("known") is True
              and prow1["holder"].get("id") == far_cid
              and bool(prow1["holder"].get("name")),
              str(prow1 and prow1.get("holder")))

        # --- (b) Own title and liege are always named ------------------------
        my_tid = mine[0]
        my_row = next((r for r in idx1["titles"] if r["id"] == my_tid), None)
        my_pr = next((r for r in pr1["realms"] if r["id"] == my_tid), None)
        check("(b) player's own title is always named in build_index and player_realms",
              my_row is not None and my_row["holder"] is not None
              and my_row["holder"].get("known") is True
              and my_row["holder"].get("id") == pid
              and my_pr is not None and my_pr["holder"] is not None
              and my_pr["holder"].get("known") is True
              and my_pr["holder"].get("id") == pid,
              str((my_row and my_row.get("holder"), my_pr and my_pr.get("holder"))))

        if serves:
            liege_tid = sorted(serves)[0]
            liege_cid = sv.holder.get(liege_tid)
            if liege_cid:
                conn.execute(
                    "MATCH (:Character {id: $p})-[r:KNOWS_NAME]->"
                    "(:Character {id: $c}) DELETE r",
                    {"p": pid, "c": liege_cid})
                idx_lg = rulers_api.build_index(conn)
                lg_row = next((r for r in idx_lg["titles"] if r["id"] == liege_tid), None)
                pr_lg = player_api.player_realms()
                lg_pr = next((r for r in pr_lg["realms"] if r["id"] == liege_tid), None)
                check("(b) liege title is always named even without KNOWS_NAME",
                      lg_row is not None and lg_row["holder"] is not None
                      and lg_row["holder"].get("known") is True
                      and lg_row["holder"].get("id") == liege_cid
                      and bool(lg_row["holder"].get("name"))
                      and lg_pr is not None and lg_pr["holder"] is not None
                      and lg_pr["holder"].get("known") is True
                      and lg_pr["holder"].get("id") == liege_cid,
                      str((lg_row and lg_row.get("holder"),
                           lg_pr and lg_pr.get("holder"))))
                nk.ensure_knows_name(conn, pid, liege_cid, "station", 0)

        # --- (c) War between two far realms hidden until declared_war learned -
        # only one unknown realm exists in the world, so the far war is a
        # rebellion inside it: two titles, two different (unknown) rulers - a
        # war needs two rulers (a ruler at war with himself mints no declaration)
        atk_top = far_tid
        def_top = far_b_tid
        check("(c) fixture: the two sides have different rulers",
              far_cid != far_b_cid and war_deeds._ruler_of_title(conn, atk_top)
              != war_deeds._ruler_of_title(conn, def_top))
        war_id = "war_fog_probe_c"
        w_det = {"atk_name": atk_top, "def_name": def_top,
                 "cb_name": "a border raid"}
        conn.execute(
            "CREATE (:WarNode {id: $id, cb: 'border_raid', "
            "attacker_title: $atk, defender_title: $def, goal_title: $def, "
            "claimant_cid: '', started_day: $d, ended_day: 0, "
            "status: 'raging', outcome: '', score: 0, tier: 'B', "
            "holy: false, detail: $det, private: false})",
            {"id": war_id, "atk": atk_top, "def": def_top, "d": day_ord,
             "det": json.dumps(w_det)})
        rk.invalidate()

        idx_w0 = rulers_api.build_index(conn)
        by_id_w0 = {r["id"]: r for r in idx_w0["titles"]}
        sh_w0 = rulers_api.build_sheet(conn, atk_top)
        check("(c) unknown far war keeps at_war False and is absent from sheet wars",
              by_id_w0[atk_top]["at_war"] is False
              and by_id_w0[def_top]["at_war"] is False
              and all(w["id"] != war_id for w in sh_w0["wars"]),
              str((by_id_w0[atk_top]["at_war"], by_id_w0[def_top]["at_war"],
                   sh_w0["wars"])))

        war_deeds.ensure_declaration(conn, war_id)
        conn.execute(
            "MATCH (:Character {id: $p})-[r:KNOWS_DEED]->(d:Deed {id: $d}) "
            "DELETE r",
            {"p": pid, "d": war_deeds.deed_id_of(war_id)})
        deeds.learn(conn, pid, war_deeds.deed_id_of(war_id), "told", now_min,
                    queue=False)

        idx_w1 = rulers_api.build_index(conn)
        by_id_w1 = {r["id"]: r for r in idx_w1["titles"]}
        sh_w1 = rulers_api.build_sheet(conn, atk_top)
        check("(c) after learning declared_war deed, at_war is True and war is on sheet",
              by_id_w1[atk_top]["at_war"] is True
              and by_id_w1[def_top]["at_war"] is True
              and any(w["id"] == war_id for w in sh_w1["wars"]),
              str((by_id_w1[atk_top]["at_war"], by_id_w1[def_top]["at_war"],
                   sh_w1["wars"])))

        # --- (d) Tier gates unchanged: UNKNOWN sheet hides army and wealth ---
        check("(d) sheet at UNKNOWN tier still hides army and wealth",
              sh0["knowledge"]["tier"] == "unknown"
              and "army" not in sh0
              and "wealth" not in sh0
              and "figures" not in sh0,
              str(sorted(sh0.keys())))
    finally:
        if conn is not None:
            ph.close_world(db, conn)

    print(f"\n{len(PASSED)} passed, {len(FAILED)} failed")
    if FAILED:
        print("FAILED: " + "; ".join(FAILED))
        sys.exit(1)


if __name__ == "__main__":
    run()
