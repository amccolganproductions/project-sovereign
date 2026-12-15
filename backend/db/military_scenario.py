"""Military options — the Military book over HTTP, on a world copy.

Boots the real backend (scenario_harness.ScenarioServer) on a pristine copy of
the source world and drives the book's endpoints the way the client does:
GET /api/military/book (the four sections), POST /api/military/act set_target
(the steward's target moves and the caps are re-read), POST /api/war/act
compose for the first lawful cause (when one stands), and put_to_council.
No pulse, no scene: the book is a ledger read and a handful of acts, so this
is a mechanics smoke — it judges nothing the player must see (CLAUDE.md law).

Run from the main checkout or a worktree:
    backend/.venv/Scripts/python.exe backend/db/military_scenario.py
"""
import os
import sys
import tempfile
import time

_HERE = os.path.dirname(os.path.abspath(__file__))
_BACKEND = os.path.dirname(_HERE)
sys.path.insert(0, _BACKEND)
sys.path.insert(0, _HERE)

from db import probe_harness as ph          # noqa: E402
from db import scenario_harness as sh       # noqa: E402

PASSED, FAILED = 0, 0


def check(label, ok, detail=""):
    global PASSED, FAILED
    if ok:
        PASSED += 1
        print(f"  PASS  {label}", flush=True)
    else:
        FAILED += 1
        print(f"  FAIL  {label}  {detail}", flush=True)


def main():
    backend_dir = _BACKEND
    src_db = ph.resolve_src_db(backend_dir)
    print(f"[scenario] source world db: {src_db}", flush=True)
    work_dir = (os.path.join(os.environ["SOVEREIGN_PROBE_WORK_DIR"], "military_scenario_tmp")
                if os.environ.get("SOVEREIGN_PROBE_WORK_DIR")
                else tempfile.mkdtemp(prefix="military_scenario_"))
    sh.copy_world(src_db, work_dir)

    with sh.ScenarioServer(backend_dir, work_dir, probe=True, no_llm=True) as server:
        server.wait_healthy(timeout_s=240.0)
        check("the realm answers on a world copy", True)

        book = server.get("/api/military/book", timeout=120.0) or {}
        for key in ("lord", "muster", "claims", "wars", "realm"):
            check(f"the book has its {key} section", isinstance(book.get(key), dict),
                  str(type(book.get(key))))
        lord = book.get("lord") or {}
        check("the lord is named and holds a war title",
              bool(lord.get("name")) and bool(lord.get("war_title")), str(lord)[:200])
        counties = (book.get("muster") or {}).get("counties") or []
        check("the muster roll lists the lord's county", len(counties) >= 1, str(len(counties)))
        people = (counties[0].get("people") if counties else None) or {}
        check("the county has people, a cap and a levy pool",
              int(people.get("total") or 0) > 0 and int(people.get("cap") or 0) >= int(people.get("total") or 0)
              and "levy_pool" in people, str({k: people.get(k) for k in ("total", "cap", "levy_pool")}))
        target_before = dict((people.get("target") or {}))
        check("the four pools stand at the defaults",
              target_before.get("fields") == 60 and target_before.get("arms") == 10, str(target_before))
        kinds = (book.get("muster") or {}).get("company_kinds") or []
        check("the company kinds table reaches the book",
              {k.get("kind") for k in kinds} >= {"spears", "bows", "horse"}, str(kinds)[:200])
        claims = book.get("claims") or {}
        check("the claims page has officers, missions and causes",
              isinstance(claims.get("officers"), dict) and isinstance(claims.get("missions"), list)
              and isinstance(claims.get("causes"), (dict, list)), str(list(claims.keys())))
        wars = book.get("wars") or {}
        check("the wars page carries the war overview", "wars" in wars and "church" in wars,
              str(list(wars.keys())))
        realm = book.get("realm") or {}
        check("the realm page lists duchies and the empire line",
              isinstance(realm.get("duchies"), list) and isinstance(realm.get("empire"), dict),
              str(list(realm.keys())))

        # The steward's target moves.
        if counties:
            cid = counties[0]["county_id"]
            res = server.post("/api/military/act",
                              {"action": "set_target", "county_id": cid, "pool": "arms", "pct": 20},
                              timeout=120.0) or {}
            check("set_target is accepted", bool(res.get("ok")), str(res)[:200])
            book2 = server.get("/api/military/book", timeout=120.0) or {}
            c2 = next((c for c in (book2.get("muster") or {}).get("counties") or []
                       if c.get("county_id") == cid), None) or {}
            t2 = ((c2.get("people") or {}).get("target") or {})
            check("the arms target now reads 20 and the pools still sum to 100",
                  t2.get("arms") == 20 and sum(int(v) for v in t2.values()) == 100, str(t2))

        # The composer, when a cause stands.
        causes_block = claims.get("causes")
        causes = (causes_block.get("causes") if isinstance(causes_block, dict) else causes_block) or []
        if causes:
            c0 = causes[0]
            comp = server.post("/api/war/act",
                               {"action": "compose", "cb": c0["cb"], "def_top": c0["def_top"]},
                               timeout=120.0) or {}
            check("compose answers with terms and the winning condition",
                  bool(comp.get("ok")) and isinstance(comp.get("terms"), list) and bool(comp.get("win")),
                  str(comp)[:300])
            if comp.get("needs_hearing") and not comp.get("heard"):
                q = server.post("/api/military/act",
                                {"action": "put_to_council", "cb": c0["cb"], "def_top": c0["def_top"]},
                                timeout=120.0) or {}
                check("the cause can be put to the council", bool(q.get("ok")), str(q)[:200])
                refused = server.post("/api/war/act",
                                      {"action": "declare", "cb": c0["cb"], "def_top": c0["def_top"],
                                       "terms": [], "body": ""}, timeout=120.0) or {}
                check("an unheard cause is refused at the seal", not refused.get("ok"),
                      str(refused)[:200])
        else:
            check("no lawful cause stands today — the composer leg is skipped", True)

        server.shutdown()

    print(f"\n[scenario] {PASSED} passed, {FAILED} failed", flush=True)
    sys.exit(1 if FAILED else 0)


if __name__ == "__main__":
    main()
