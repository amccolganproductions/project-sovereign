"""
cooked_books_probe.py — Hidden True Tally, search unsellable exemption,
audit discovery & reconciliation, and bounded prompt awareness (Epic 2.5 S2).

Runs on a COPY of the world (never the live file):
    backend\\.venv\\Scripts\\python.exe backend\\db\\run_probes.py --probe cooked_books_probe
"""
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))
if not os.environ.get("SOVEREIGN_WORLD_DIR"):
    print("REFUSING to run: SOVEREIGN_WORLD_DIR unset - use run_probes.py.")
    sys.exit(2)
os.environ.setdefault("SOVEREIGN_NO_LLM", "1")

import kuzu  # noqa: E402
import scene_context  # noqa: E402
from db import captain, cooked_books as cb, deeds, finance_audit as fa  # noqa: E402
from db import finance_engine as fe, justice_engine as je  # noqa: E402
from db import outfit_store, probe_fixtures, room_items, search, strongbox, world_paths  # noqa: E402

PASS = 0
FAIL = 0
BASE = 405000


def check(label, ok, detail=""):
    global PASS, FAIL
    if ok:
        PASS += 1
        print(f"  ok    {label}")
    else:
        FAIL += 1
        print(f"  FAIL  {label}  {detail}")


def _rows(conn, q, p=None):
    res = conn.execute(q, p or {})
    out = []
    while res.has_next():
        out.append(res.get_next())
    return out


def _one(conn, q, p=None):
    r = _rows(conn, q, p)
    return r[0] if r else None


def _char(conn, cid, name="", roles=(), traits=(), stw=10, council=""):
    probe_fixtures.create_cypher(
        conn,
        "CREATE (c:Character {id: $id, name: $n, gold: 100, roles: $r, "
        "council_of: $co, visible_traits: $t, hidden_traits: [], stewardship: $s, "
        "is_noble: false, is_dead: false})",
        {"id": cid, "n": name or cid, "r": list(roles), "co": council,
         "t": list(traits), "s": stw},
    )


def _loc(conn, lid, name, ltype, blob=None):
    conn.execute(
        "CREATE (l:LocationNode {id: $id, name: $n, type: $t, blob: $b, "
        "polygon: '', footprint: '', visual_buildings: '', visual_roads: ''})",
        {"id": lid, "n": name, "t": ltype, "b": json.dumps(blob or {})},
    )


def _contains(conn, a, b):
    conn.execute("MATCH (x:LocationNode {id: $a}), (y:LocationNode {id: $b}) "
                 "CREATE (x)-[:CONTAINS]->(y)", {"a": a, "b": b})


def _title(conn, tid, name, holder, gold=10000):
    conn.execute("CREATE (t:TitleNode {id: $id, name: $n, tier: 'Count', gold: $g, "
                 "military_strength: 0, succession_law: '', polygon: ''})",
                 {"id": tid, "n": name, "g": int(gold)})
    conn.execute("MATCH (c:Character {id: $c}), (t:TitleNode {id: $t}) "
                 "CREATE (c)-[:HOLDS_TITLE]->(t)", {"c": holder, "t": tid})


def _passive_glint_ids(conn, room_id):
    """Mirrors main.py's passive room-items filter (skipping hidden_by)."""
    out = []
    for iid, _name, raw in _rows(
            conn, "MATCH (i:ItemNode)-[:ITEM_AT]->(r:LocationNode {id: $rid}) "
                  "WHERE NOT coalesce(i.bonus, '') IN ['chest', 'strongbox'] "
                  "RETURN i.id, i.name, i.blob ORDER BY i.id", {"rid": room_id}):
        if '"hidden_by"' in str(raw or "") and json.loads(raw).get("hidden_by"):
            continue
        out.append(iid)
    return out


def main():
    print("=== cooked books probe (Epic 2.5 S2) ===")
    db = kuzu.Database(world_paths.db_file())
    conn = kuzu.Connection(db)
    real_forts, real_res = strongbox._player_forts, captain._seat_residents
    try:
        fe.ensure_schema(conn)
        deeds.configure(conn)
        deeds.ensure_schema(conn)
        je.configure(conn)

        prow = _one(conn, "MATCH (p:Character) WHERE 'Player' IN p.roles RETURN p.id ORDER BY p.id LIMIT 1")
        if prow:
            pid = prow[0]
        else:
            pid = "cb_player"
            _char(conn, pid, "Lord Test", roles=("Player",))

        # ------------------------------------------------------------------
        # 0. Guarded read BEFORE GameState.statecraft_books exists
        # ------------------------------------------------------------------
        print("\n0. guarded read without statecraft_books column")
        if not outfit_store.has_column(conn, "GameState", "statecraft_books"):
            check("books_discovery_line returns '' when statecraft_books column is absent",
                  scene_context.books_discovery_line(conn, "any_room", [pid], BASE) == "")

        # Build test fort & rooms
        _loc(conn, "cb_fort", "Blackstone Keep", "Fortification")
        _loc(conn, "cb_keep", "Keep", "Structure")
        _loc(conn, "cb_steward_ch", "Steward's Chamber", "Room", {"room_role": "officer_chamber"})
        _loc(conn, "cb_counting", "Counting Room", "Room", {"room_role": "counting"})
        _loc(conn, "cb_council", "Council Chamber", "Room", {"room_role": "council"})
        _loc(conn, "cb_tavern", "Common Room", "Room", {"room_role": "tavern"})
        _contains(conn, "cb_fort", "cb_keep")
        for r in ("cb_steward_ch", "cb_counting", "cb_council", "cb_tavern"):
            _contains(conn, "cb_keep", r)

        _title(conn, "cb_tid1", "County of Blackstone", pid, gold=10000)
        _char(conn, "cb_stw_bad", "Godwin the Sly", roles=("Steward",), traits=("Greedy", "Deceitful"), stw=10, council=pid)
        _char(conn, "cb_chanc", "Aelfric", roles=("Chancellor",), stw=14, council=pid)
        _char(conn, "cb_spy", "Wulfric", roles=("Spymaster",), stw=10, council=pid)
        _char(conn, "cb_groom", "Tom the Groom", roles=("Groom",), stw=6)
        _char(conn, "cb_foreign_stw", "Foreign Steward", roles=("Steward",), stw=9, council="other_lord")
        conn.execute("MATCH (c:Character {id: 'cb_stw_bad'}), (r:LocationNode {id: 'cb_steward_ch'}) "
                     "CREATE (c)-[:SLEEPS_AT]->(r)")

        # ------------------------------------------------------------------
        # 1. Dishonest skim mints physical hidden tally; honest mints none
        # ------------------------------------------------------------------
        print("\n1. dishonest skim mints hidden tally; honest mints none")
        d1 = fa.record_skim_deed(
            conn, {}, "cb_tid1",
            {"cid": "cb_stw_bad", "pence": 600, "month_key": "1066-08", "real_coin": 4000},
            BASE - 60, pid, "cb_fort", "", is_player=True,
        )
        d2 = fa.record_skim_deed(
            conn, {}, "cb_tid1",
            {"cid": "cb_stw_bad", "pence": 750, "month_key": "1066-09", "real_coin": 5000},
            BASE - 30, pid, "cb_fort", "", is_player=True,
        )
        # Idempotent replay of 1066-09 must not duplicate
        fa.record_skim_deed(
            conn, {}, "cb_tid1",
            {"cid": "cb_stw_bad", "pence": 750, "month_key": "1066-09", "real_coin": 5000},
            BASE - 30, pid, "cb_fort", "", is_player=True,
        )
        tid_item = cb.tally_id("cb_tid1", "cb_stw_bad")
        irow = _one(conn, "MATCH (i:ItemNode {id: $id}) RETURN i.id, i.name, i.value, i.bonus, i.blob",
                    {"id": tid_item})
        check("hidden tally ItemNode minted with all STRING columns non-null (Law #10)",
              irow is not None and all(isinstance(irow[k], str) and irow[k] != "" for k in (0, 1, 3, 4))
              and irow[3] == "statecraft_book", str(irow))
        iblob = json.loads(irow[4])
        check("hidden tally blob contract matches spec (kind, book_type, visual_kind, unsellable, hidden_by)",
              iblob.get("kind") == "statecraft_book" and iblob.get("book_type") == "hidden_tally"
              and iblob.get("visual_kind") == "hidden_tally" and iblob.get("unsellable") is True
              and iblob.get("title_id") == "cb_tid1" and iblob.get("steward_cid") == "cb_stw_bad"
              and iblob.get("hidden_by") == "cb_stw_bad" and len(iblob.get("entries") or []) == 2,
              str(iblob))
        at_row = _one(conn, "MATCH (i:ItemNode {id: $id})-[:ITEM_AT]->(r:LocationNode) RETURN r.id",
                      {"id": tid_item})
        check("placed ITEM_AT the Steward's chamber", at_row and at_row[0] == "cb_steward_ch", str(at_row))
        check("invisible to passive room glint while hidden_by is set",
              tid_item not in _passive_glint_ids(conn, "cb_steward_ch")
              and all(p["id"] != tid_item for p in room_items.items_in_room(conn, "cb_steward_ch", viewer_cid=pid)))

        # Fallback placement to counting room when steward has no SLEEPS_AT
        _char(conn, "cb_stw_noc", "Osbern", roles=("Steward",), traits=("Greedy",), stw=9)
        _title(conn, "cb_tid_fb", "County of Fallback", pid, gold=5000)
        cb.record_hidden_tally(conn, "cb_tid_fb", "cb_stw_noc", "1066-09", 3000, 2600, 400, BASE - 10, fort_id="cb_fort")
        fb_at = _one(conn, "MATCH (i:ItemNode {id: $id})-[:ITEM_AT]->(r:LocationNode) RETURN r.id",
                     {"id": cb.tally_id("cb_tid_fb", "cb_stw_noc")})
        check("falls back to counting room when steward has no chamber", fb_at and fb_at[0] == "cb_counting", str(fb_at))

        # 24-month cap check
        for m in range(1, 29):
            yr = 1064 + (m - 1) // 12
            mo = ((m - 1) % 12) + 1
            cb.record_hidden_tally(conn, "cb_tid_fb", "cb_stw_noc", f"{yr:04d}-{mo:02d}", 2000, 1800, 200, BASE - 900 + m * 30, fort_id="cb_fort")
        cap_diff = cb.compare_tally(conn, cb.tally_id("cb_tid_fb", "cb_stw_noc"))
        check("entries capped to latest 24 months", cap_diff and len(cap_diff["rows"]) == 24, str(len(cap_diff["rows"]) if cap_diff else None))

        # Honest steward NEVER mints a hidden tally
        saint = next(f"cb_saint_{i}" for i in range(400) if fe.h01(f"honest|cb_saint_{i}") < 0.85)
        _char(conn, saint, "Bede the Honest", roles=("Steward",), traits=("Honest", "Just", "Pious", "Diligent"), stw=11)
        _title(conn, "cb_tid_hon", "County of Virtue", pid, gold=8000)
        hs = {"steward": {"cb_tid_hon": {"cid": saint, "stw": 11, "honest": True, "honest_cid": saint}}}
        mout = fa.month_step(conn, hs, {"id": "cb_tid_hon", "tier": "Count", "gold": 8000, "holder_cid": pid},
                             {"year": 1066, "month": 10, "coin_render": {"c1": 4000},
                              "steward": {"cid": saint, "stw": 11}, "h01": fe.h01})
        hon_res = cb.record_hidden_tally(conn, "cb_tid_hon", saint, "1066-10", 4000, 4000, 0, BASE)
        hon_node = _one(conn, "MATCH (i:ItemNode {id: $id}) RETURN i.id", {"id": cb.tally_id("cb_tid_hon", saint)})
        check("honest steward skims 0 and mints no hidden tally",
              mout["flags"] == {} and hon_res is None and hon_node is None)

        # ------------------------------------------------------------------
        # 2. compare_tally exact diff + search.search_room unsellable exemption & seize
        # ------------------------------------------------------------------
        print("\n2. compare_tally & search.search_room / seize (unsellable exemption)")
        diff0 = cb.compare_tally(conn, tid_item)
        check("compare_tally returns exact Reported vs True bottom-line diff",
              diff0 and diff0["title_id"] == "cb_tid1" and diff0["steward_cid"] == "cb_stw_bad"
              and diff0["steward_name"] == "Godwin the Sly"
              and diff0["total_real_d"] == 9000 and diff0["total_reported_d"] == 7650
              and diff0["total_skim_d"] == 1350 and len(diff0["rows"]) == 2 and diff0["hidden"] is True,
              str(diff0))

        # Add a non-book unsellable item (MUST stay hidden from search_room) AND a stolen statecraft_book (MUST be found)
        conn.execute("CREATE (i:ItemNode {id: 'cb_relic', name: 'Fixed Altar', value: 0, bonus: '', blob: $b})",
                     {"b": json.dumps({"kind": "fixture", "unsellable": True})})
        conn.execute("MATCH (i:ItemNode {id: 'cb_relic'}), (r:LocationNode {id: 'cb_steward_ch'}) CREATE (i)-[:ITEM_AT]->(r)")
        conn.execute("CREATE (i:ItemNode {id: 'cb_stolen_ledger', name: 'Rival Ledger', value: 0, bonus: 'statecraft_book', blob: $b})",
                     {"b": json.dumps({"kind": "statecraft_book", "book_type": "ledger", "unsellable": True})})
        conn.execute("MATCH (i:ItemNode {id: 'cb_stolen_ledger'}), (r:LocationNode {id: 'cb_steward_ch'}) CREATE (i)-[:ITEM_AT]->(r)")

        # Ensure GameState.statecraft_books column exists on this probe copy for discovery logging tests
        if not outfit_store.has_column(conn, "GameState", "statecraft_books"):
            conn.execute("ALTER TABLE GameState ADD statecraft_books STRING DEFAULT ''")

        strongbox._player_forts = lambda _c: {"cb_fort"}
        captain._seat_residents = lambda _c, f: [("cb_stw_bad",), ("cb_chanc",)] if f == "cb_fort" else []

        # Teach d1 as 'told' first to verify uncover upgrades 'told' -> 'evidence' and learns d2 fresh
        deeds.learn(conn, pid, d1, "told", (BASE - 5) * 1440, queue=False)
        sres = search.search_room(conn, pid, "cb_steward_ch")
        sids = {e["id"]: e for e in sres["items"]}
        check("search_room finds hidden tally despite unsellable=True",
              tid_item in sids and sids[tid_item].get("book_type") == "hidden_tally", str(sids))
        check("search_room finds other unsellable statecraft_books",
              "cb_stolen_ledger" in sids, str(sids))
        check("search_room still skips non-book unsellable items",
              "cb_relic" not in sids, str(sids))

        diff1 = cb.compare_tally(conn, tid_item)
        check("search_room uncovering cleared hidden_by (now visible to passive glint)",
              diff1 and diff1["hidden"] is False and tid_item in _passive_glint_ids(conn, "cb_steward_ch"), str(diff1))
        check("uncover taught unlearned skim deed and upgraded 'told' to 'evidence'",
              deeds.via_of(conn, pid, d1) == "evidence" and deeds.via_of(conn, pid, d2) == "evidence",
              f"{deeds.via_of(conn, pid, d1)} / {deeds.via_of(conn, pid, d2)}")
        case_row = _one(conn, "MATCH (k:CaseNode) WHERE k.deed_id IN [$a, $b] RETURN k.id, k.state ORDER BY k.id LIMIT 1",
                        {"a": d1, "b": d2})
        check("uncover opened/linked a CaseNode inquiry", case_row is not None and case_row[1] == "inquiry", str(case_row))

        sz = search.seize(conn, pid, case_row[0], tid_item, "cb_steward_ch", "cb_steward_ch")
        sz_own = _one(conn, "MATCH (c:Character)-[:OWNS_ITEM]->(i:ItemNode {id: $i}) RETURN c.id", {"i": tid_item})
        sz_at = _one(conn, "MATCH (i:ItemNode {id: $i})-[:ITEM_AT]->(l:LocationNode) RETURN l.id", {"i": tid_item})
        sz_blob = json.loads(_one(conn, "MATCH (i:ItemNode {id: $i}) RETURN i.blob", {"i": tid_item})[0])
        check("search.seize transfers hidden tally to lord, removes ITEM_AT, keeps unsellable=True, returns diff",
              sz.get("ok") and sz_own and sz_own[0] == pid and sz_at is None
              and sz_blob.get("unsellable") is True and sz_blob.get("seized") == case_row[0]
              and (sz.get("tally") or {}).get("total_skim_d") == 1350, str(sz))

        # ------------------------------------------------------------------
        # 3. resolve_audits uncovers hidden tally + reconciles concealed chest shortfall
        # ------------------------------------------------------------------
        print("\n3. resolve_audits uncovers hidden tally & reconciles concealed shortfall")
        _title(conn, "cb_tid2", "County of Ashwick", pid, gold=7200)
        _char(conn, "cb_stw_aud", "Ranulf", roles=("Steward",), traits=("Greedy", "Deceitful"), stw=10)
        d3 = fa.record_skim_deed(
            conn, {}, "cb_tid2",
            {"cid": "cb_stw_aud", "pence": 500, "month_key": "1066-09", "real_coin": 3200},
            BASE - 25, pid, "cb_fort", "", is_player=True,
        )
        aud_tally = cb.tally_id("cb_tid2", "cb_stw_aud")
        check("audit tally starts hidden", cb.compare_tally(conn, aud_tally)["hidden"] is True)

        # Seed a concealed chest shortfall (books claim 9000d, chest actually holds 7200d -> 1800d short)
        st_bk = cb._load_books_state(conn) or {}
        st_bk.setdefault("book_bal", {})["cb_tid2"] = {
            "bal_d": 9000, "reconciled_day": BASE - 30, "shortfall_known_d": 0,
            "shortfall_day": 0, "shortfall_note": "", "concealed_d": 1800,
        }
        st_bk["discovered_recent"] = []
        cb._save_books_state(conn, st_bk)

        fst = fe._load_state(conn)
        fst.setdefault("steward", {})["cb_tid2"] = {"cid": "cb_stw_aud", "stw": 10, "honest": False, "honest_cid": "cb_stw_aud"}
        fst.pop("audit", None)
        fe._save_state(conn, fst)

        # Failed audit must NOT uncover tally or reconcile shortfall
        fa.start_audit(conn, pid, "cb_tid2", "cb_chanc", day_ord=BASE)
        fst = fe._load_state(conn)
        fa.resolve_audits(conn, fst, BASE + 7, lambda _k: 0.999)
        fe._save_state(conn, fst)
        check("failed audit leaves hidden tally hidden and shortfall concealed",
              cb.compare_tally(conn, aud_tally)["hidden"] is True
              and cb._load_books_state(conn)["book_bal"]["cb_tid2"]["concealed_d"] == 1800)

        # Successful audit uncovers tally AND reconciles concealed chest shortfall
        fa.start_audit(conn, pid, "cb_tid2", "cb_chanc", day_ord=BASE + 8)
        fst = fe._load_state(conn)
        ares = fa.resolve_audits(conn, fst, BASE + 15, lambda _k: 0.0)
        fe._save_state(conn, fst)
        after_bk = cb._load_books_state(conn)
        bal2 = after_bk["book_bal"]["cb_tid2"]
        kinds_logged = {e.get("kind") for e in after_bk.get("discovered_recent") or ()}
        check("successful audit uncovers hidden tally and attaches diff",
              len(ares) == 1 and ares[0].get("tally_id") == aud_tally
              and cb.compare_tally(conn, aud_tally)["hidden"] is False
              and deeds.via_of(conn, "cb_chanc", d3) == "evidence", str(ares))
        check("successful audit reconciles concealed chest shortfall and logs both discoveries",
              bal2["bal_d"] == 7200 and bal2["concealed_d"] == 0 and bal2["shortfall_known_d"] == 1800
              and ares[0].get("chest_shortfall_d") == 1800
              and {"hidden_tally", "chest_shortfall"} <= kinds_logged, f"{bal2} {kinds_logged}")

        # ------------------------------------------------------------------
        # 4. scene_context.books_discovery_line (<=140 chars, 7-day window, officer/room gating)
        # ------------------------------------------------------------------
        print("\n4. scene_context.books_discovery_line & untouched spectacle_line")
        now_d = BASE + 15
        line_stw = scene_context.books_discovery_line(conn, "cb_tavern", ["cb_stw_bad"], now_d)
        line_ch = scene_context.books_discovery_line(conn, "cb_tavern", ["cb_chanc"], now_d)
        line_spy = scene_context.books_discovery_line(conn, "cb_tavern", ["cb_spy"], now_d)
        line_room = scene_context.books_discovery_line(conn, "cb_council", ["cb_groom"], now_d)
        line_cnt = scene_context.books_discovery_line(conn, "cb_counting", ["cb_groom"], now_d)
        line_none = scene_context.books_discovery_line(conn, "cb_tavern", ["cb_groom"], now_d)
        line_for = scene_context.books_discovery_line(conn, "cb_tavern", ["cb_foreign_stw"], now_d)
        line_day7 = scene_context.books_discovery_line(conn, "cb_tavern", ["cb_chanc"], now_d + 7)
        line_day8 = scene_context.books_discovery_line(conn, "cb_tavern", ["cb_chanc"], now_d + 8)

        check("emits <=140-char plain-prose sentence (no quotes) for Steward/Chancellor/Spymaster",
              all(ln and len(ln) <= 140 and '"' not in ln and "'" not in ln
                  for ln in (line_stw, line_ch, line_spy)),
              f"{line_stw!r} | {line_ch!r} | {line_spy!r}")
        check("emits in Council and Counting rooms even with non-officer participant",
              bool(line_room) and bool(line_cnt) and len(line_room) <= 140, f"{line_room!r} | {line_cnt!r}")
        check("returns '' for unrelated room and non-officer or foreign steward",
              line_none == "" and line_for == "", f"groom={line_none!r} foreign={line_for!r}")
        check("active on day +7, silent on day +8 (strict 7-day window)",
              bool(line_day7) and line_day8 == "", f"d7={line_day7!r} d8={line_day8!r}")

        # Test hidden_tally wording specifically
        st_only_tally = cb._load_books_state(conn)
        st_only_tally["discovered_recent"] = [
            {"kind": "hidden_tally", "tid": "cb_tid1", "day": now_d, "amount_d": 1350, "note": "tally"}
        ]
        cb._save_books_state(conn, st_only_tally)
        line_t = scene_context.books_discovery_line(conn, "cb_council", [], now_d)
        check("hidden_tally discovery renders compact <=140-char tally sentence",
              bool(line_t) and len(line_t) <= 140 and "tally" in line_t.lower() and '"' not in line_t, repr(line_t))

        # Verify spectacle_line untouched
        sp = scene_context.spectacle_line({"spectacle": {"kind": "stocks", "subject_id": "x", "subject_name": "Hugh", "place_name": "York"}})
        check("Wave 1 spectacle_line preserved untouched", "stocks" in sp and "Hugh" in sp and len(sp) <= 140, repr(sp))

        # Empty discovered_recent -> zero noise
        st_only_tally["discovered_recent"] = []
        cb._save_books_state(conn, st_only_tally)
        check("zero noise when discovered_recent is empty",
              scene_context.books_discovery_line(conn, "cb_council", ["cb_chanc"], now_d) == "")
    finally:
        strongbox._player_forts, captain._seat_residents = real_forts, real_res
        del conn
        db.close()
    print(f"\n=== {PASS} passed, {FAIL} failed ===")
    sys.exit(0 if FAIL == 0 else 1)


if __name__ == "__main__":
    main()
