"""
Circle-endpoint EQUIVALENCE probe (movement-overhaul W2).

The bulk ctx path must produce BYTE-IDENTICAL rows to the original
per-member point reads, for all four groups — proven here by running the
endpoint both ways (SOVEREIGN_CIRCLE_CTX=0/1) on the same world copy and
deep-diffing the JSON. Also pins the WIDOW_OF trap: the late spouse must
keep tier 2 on the batched path (tiers_for's kin walk cannot see WIDOW_OF;
fam_ids carries it).

    powershell -ExecutionPolicy Bypass -File backend\\db\\run_probe.ps1 circle_probe.py -World <id>
"""
import json
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
from db import probe_fixtures  # noqa: E402

if not os.environ.get("SOVEREIGN_WORLD_DIR"):
    print("REFUSING to run: SOVEREIGN_WORLD_DIR unset — use run_probe.ps1.")
    sys.exit(2)
os.environ.setdefault("SOVEREIGN_NO_LLM", "1")

import main  # noqa: E402
import player_api  # noqa: E402

PASSED, FAILED = [], []


def check(name, cond):
    (PASSED if cond else FAILED).append(name)
    print(("PASS " if cond else "FAIL ") + name)


def rows(q, p=None):
    res = main.conn.execute(q, p or {})
    out = []
    while res.has_next():
        out.append(res.get_next())
    return out


class QueryCounter:
    def __init__(self):
        self.n = 0
        self._orig = None

    def __enter__(self):
        orig = main.conn.execute

        def counting(*a, **k):
            self.n += 1
            return orig(*a, **k)

        main.conn.execute = counting
        self._orig = orig
        return self

    def __exit__(self, *exc):
        main.conn.execute = self._orig
        return False


def circle(group, use_ctx):
    os.environ["SOVEREIGN_CIRCLE_CTX"] = "1" if use_ctx else "0"
    with QueryCounter() as qc:
        payload = player_api.player_circle(group)
    return payload, qc.n


def run():
    print(f"world copy: {os.environ['SOVEREIGN_WORLD_DIR']}")
    player, _ = main.fetch_characters(main.conn)
    pid = player["id"]

    # --- stage: a late spouse (the WIDOW_OF trap) -------------------------
    probe_fixtures.create_cypher(main.conn, "CREATE (c:Character {id: 'probe_widow_1', name: 'Aldgyth of the "
         "Probe', is_dead: true, is_noble: true, gender: 'Female', "
         "roles: ['Noble']})")
    rows("MATCH (a:Character {id: $p}), (b:Character {id: 'probe_widow_1'}) "
         "CREATE (a)-[:WIDOW_OF]->(b)", {"p": pid})
    fam = player_api._family_of(pid)
    widow_in_fam = any(cid == "probe_widow_1"
                       for cid, _n in fam.get("Spouse", []))
    check("stage: the late spouse joins the family map", widow_in_fam)

    # --- stage: a sighting, so the Known group exercises last-seen -------
    met = [r[0] for r in rows(
        "MATCH (a:Character {id: $p})-[:HAS_MET]-(b:Character) "
        "RETURN DISTINCT b.id LIMIT 1", {"p": pid})]
    if met:
        try:
            from db import drama_engine as de
            from db.idle_engine import _note_sighting
            anyroom = rows("MATCH (l:LocationNode) WHERE l.type = 'Room' "
                           "RETURN l.id LIMIT 1")
            if anyroom:
                _note_sighting(pid, met[0], anyroom[0][0],
                               de.now_abs(main.conn))
        except Exception as ex:
            print(f"  (sighting stage skipped: {ex})")

    # --- equivalence, all four groups -------------------------------------
    counts = {}
    for group in ("family", "council", "court", "known"):
        old, n_old = circle(group, use_ctx=False)
        new, n_new = circle(group, use_ctx=True)
        counts[group] = (n_old, n_new, len(old.get("rows") or []))

        # Row ORDER is not contractual (the client regroups and re-sorts by
        # relation/dob) and kuzu result order varies between calls — compare
        # id-sorted payloads.
        def _norm(payload):
            p = dict(payload)
            p["rows"] = sorted((payload.get("rows") or []),
                               key=lambda r: r["id"])
            return json.dumps(p, sort_keys=True, default=str)

        s_old, s_new = _norm(old), _norm(new)
        if s_old != s_new:
            by_id_old = {r["id"]: r for r in old.get("rows") or []}
            by_id_new = {r["id"]: r for r in new.get("rows") or []}
            for rid in sorted(set(by_id_old) | set(by_id_new)):
                a, b = by_id_old.get(rid), by_id_new.get(rid)
                if json.dumps(a, sort_keys=True, default=str) != \
                        json.dumps(b, sort_keys=True, default=str):
                    print(f"  (first diff in '{group}' id={rid}:\n"
                          f"   old={a}\n   new={b})")
                    break
        check(f"{group}: ctx rows identical to point-read rows "
              f"(n={counts[group][2]}, queries {n_old} -> {n_new})",
              s_old == s_new)

    # --- the widow keeps her tier on the batched path ---------------------
    os.environ["SOVEREIGN_CIRCLE_CTX"] = "1"
    fam_payload = player_api.player_circle("family")
    widow_row = next((r for r in fam_payload["rows"]
                      if r["id"] == "probe_widow_1"), None)
    check("the late spouse keeps tier 2 on the batched path",
          bool(widow_row) and widow_row["tier"] == 2)

    # --- bounded cost ------------------------------------------------------
    fam_old, fam_new, fam_n = counts["family"]
    check(f"family query count bounded (old={fam_old}, new={fam_new})",
          fam_new <= 50 and fam_new < fam_old)
    worst_new = max(n for _o, n, _c in counts.values())
    # 70, was 60: the facade derives the player's liege once per request
    # (db/lieges.py, ~5 fixed queries), not per row.
    check(f"every group bounded under 70 queries (worst={worst_new})",
          worst_new <= 70)

    # --- bug 160921: Court excludes unmet non-placeholder staff & transient visitors ---
    my_fort = player_api._home_fort_of(pid)
    if my_fort:
        fid = my_fort["id"]
        keep_room = rows(
            "MATCH (f:LocationNode {id: $f})-[:CONTAINS]->(s:LocationNode)"
            "-[:CONTAINS]->(r:LocationNode) "
            "WHERE r.type = 'Room' RETURN r.id ORDER BY r.id LIMIT 1",
            {"f": fid},
        )
        other_loc = rows(
            "MATCH (l:LocationNode) WHERE l.type = 'Fortification' AND l.id <> $f "
            "RETURN l.id ORDER BY l.id LIMIT 1",
            {"f": fid},
        )
        rid = keep_room[0][0] if keep_room else fid
        oid = other_loc[0][0] if other_loc else ""
        # 1) Unmet non-placeholder resident staff -> must NOT appear in Court
        probe_fixtures.create_cypher(
            main.conn,
            "CREATE (c:Character {id: 'probe_unmet_staff', name: 'Gode of the Kitchen', "
            "is_dead: false, is_noble: false, is_placeholder: false, gender: 'Female', "
            "roles: ['Cook'], home_id: $f})",
            {"f": fid},
        )
        rows("MATCH (c:Character {id: 'probe_unmet_staff'}), (r:LocationNode {id: $r}) "
             "CREATE (c)-[:LOCATED_IN]->(r)", {"r": rid})
        # 2) Met resident courtier -> MUST appear in Court
        probe_fixtures.create_cypher(
            main.conn,
            "CREATE (c:Character {id: 'probe_met_courtier', name: 'Osric of the Hall', "
            "is_dead: false, is_noble: true, is_placeholder: false, gender: 'Male', "
            "roles: ['Courtier'], home_id: $f})",
            {"f": fid},
        )
        rows("MATCH (c:Character {id: 'probe_met_courtier'}), (r:LocationNode {id: $r}) "
             "CREATE (c)-[:LOCATED_IN]->(r)", {"r": rid})
        rows("MATCH (p:Character {id: $p}), (c:Character {id: 'probe_met_courtier'}) "
             "CREATE (p)-[:HAS_MET]->(c)", {"p": pid})
        # 3) Sworn Household Knight (even unmet/placeholder) -> MUST appear in Court
        probe_fixtures.create_cypher(
            main.conn,
            "CREATE (c:Character {id: 'probe_sworn_kn', name: 'Sir Wulfric', "
            "is_dead: false, is_noble: true, is_placeholder: true, gender: 'Male', "
            "roles: ['Household Knight'], home_id: $f})",
            {"f": fid},
        )
        # 4) Transient visitor in the keep (home elsewhere, even met) -> must NOT appear
        if oid:
            probe_fixtures.create_cypher(
                main.conn,
                "CREATE (c:Character {id: 'probe_transient_vis', name: 'Baldwin the Pedlar', "
                "is_dead: false, is_noble: false, is_placeholder: false, gender: 'Male', "
                "roles: ['Merchant'], home_id: $o})",
                {"o": oid},
            )
            rows("MATCH (c:Character {id: 'probe_transient_vis'}), (r:LocationNode {id: $r}) "
                 "CREATE (c)-[:LOCATED_IN]->(r)", {"r": rid})
            rows("MATCH (p:Character {id: $p}), (c:Character {id: 'probe_transient_vis'}) "
                 "CREATE (p)-[:HAS_MET]->(c)", {"p": pid})
        for use_ctx in (False, True):
            tag = "ctx" if use_ctx else "inline"
            cp, _ = circle("court", use_ctx=use_ctx)
            cids = {r["id"] for r in cp.get("rows") or []}
            check(f"court ({tag}): unmet non-placeholder staff excluded",
                  "probe_unmet_staff" not in cids)
            check(f"court ({tag}): met castle resident included",
                  "probe_met_courtier" in cids)
            check(f"court ({tag}): sworn Household Knight included",
                  "probe_sworn_kn" in cids)
            if oid:
                check(f"court ({tag}): transient visitor excluded",
                      "probe_transient_vis" not in cids)

    print(f"\ncounts: {counts}")
    print(f"{len(PASSED)} passed, {len(FAILED)} failed")
    if FAILED:
        for f in FAILED:
            print("  FAILED: " + f)
    return 0 if not FAILED else 1


if __name__ == "__main__":
    sys.exit(run())
