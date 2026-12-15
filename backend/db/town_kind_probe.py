"""
town_kind_probe.py — probe that a Settlement's Town/City rank comes from its own
stored blob.kind ('Town' | 'City'), never from its county's wealth multiplier,
with the old wealth-based fallback preserved when blob.kind is absent.

Run through the runner (it hands this probe a pristine world copy):
    backend/.venv/Scripts/python.exe backend/db/run_probes.py --probe town_kind_probe

Checks:
  K1. venues.settlement_context answers "Town" for the Town and "City" for the City
      in a rich county (wealth_mult >= 2.0);
  K2. trade_engine._settlement_of likewise;
  K3. econ_catalog._settlement_rank ranks the Town as "Town" and the City as "City";
  K4. with the `kind` key removed from a settlement's blob, each function answers
      what the old wealth-based rule gave;
  K5. for a Village, each function's answer is unchanged ("Village").
"""
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))
os.environ.setdefault("SOVEREIGN_NO_LLM", "1")

import kuzu  # noqa: E402
from db import econ_catalog as ec  # noqa: E402
from db import trade_engine as te  # noqa: E402
from db import venues  # noqa: E402
from db import world_paths  # noqa: E402

PASS = 0
FAIL = 0


def check(label, ok, detail=""):
    global PASS, FAIL
    if ok:
        PASS += 1
        print(f"  ok    {label}")
    else:
        FAIL += 1
        print(f"  FAIL  {label}  {detail}")


def skip(label, reason=""):
    print(f"  SKIP: {label}" + (f" ({reason})" if reason else ""))


def _rows(conn, q, p=None):
    res = conn.execute(q, p or {})
    out = []
    while res.has_next():
        out.append(res.get_next())
    return out


def _one(conn, q, p=None):
    r = _rows(conn, q, p)
    return r[0] if r else None


def _json(raw):
    if isinstance(raw, dict):
        return dict(raw)
    try:
        v = json.loads(raw) if raw else {}
    except (TypeError, ValueError):
        v = {}
    return dict(v) if isinstance(v, dict) else {}


def _set_blob(conn, node_id, raw_str):
    conn.execute(
        "MATCH (n:LocationNode {id: $id}) SET n.blob = $b",
        {"id": node_id, "b": raw_str if raw_str is not None else ""},
    )


def run_probe(conn):
    by_county = {}
    for cid, cblob, sid, stype, sname, sblob in _rows(
        conn,
        "MATCH (c:LocationNode {type: 'County'})-[:CONTAINS]->(s:LocationNode) "
        "WHERE s.type = 'Settlement' "
        "RETURN c.id, c.blob, s.id, s.type, s.name, s.blob ORDER BY c.id, s.id",
    ):
        by_county.setdefault(cid, [cblob, []])[1].append((sid, stype, sname, sblob))

    multi_cid = next(
        (cid for cid in sorted(by_county) if len(by_county[cid][1]) >= 2), None
    )

    if multi_cid is None:
        skip(
            "K1-K4",
            "no county with >= 2 Settlements in this world; minting nothing",
        )
    else:
        orig_cblob, setts = by_county[multi_cid]
        # Prefer one existing Town and one existing City if present, else first two
        town_entry = next(
            (e for e in setts if _json(e[3]).get("kind") == "Town"), None
        )
        city_entry = next(
            (e for e in setts if _json(e[3]).get("kind") == "City" and e != town_entry),
            None,
        )
        if town_entry is None or city_entry is None:
            town_entry, city_entry = setts[0], setts[1]
        elif town_entry == city_entry:
            town_entry, city_entry = setts[0], setts[1]

        town_sid, _ttype, town_name, orig_town_blob = town_entry
        city_sid, _ctype, city_name, orig_city_blob = city_entry

        try:
            # Force county wealth_mult >= 2.0 and explicit Town / City kinds on the copy
            c_rich = _json(orig_cblob)
            c_rich["wealth_mult"] = 2.5
            _set_blob(conn, multi_cid, json.dumps(c_rich))

            t_blob = _json(orig_town_blob)
            t_blob["kind"] = "Town"
            _set_blob(conn, town_sid, json.dumps(t_blob))

            ci_blob = _json(orig_city_blob)
            ci_blob["kind"] = "City"
            _set_blob(conn, city_sid, json.dumps(ci_blob))

            # K1. venues.settlement_context
            print("\nK1. venues.settlement_context answers by blob.kind in a rich county")
            ctx_town = venues.settlement_context(conn, town_sid)
            ctx_city = venues.settlement_context(conn, city_sid)
            check(
                "K1: venues.settlement_context answers ('Town', 2.5) for the Town",
                ctx_town == ("Town", 2.5),
                f"got={ctx_town}",
            )
            check(
                "K1: venues.settlement_context answers ('City', 2.5) for the City",
                ctx_city == ("City", 2.5),
                f"got={ctx_city}",
            )

            # K2. trade_engine._settlement_of
            print("\nK2. trade_engine._settlement_of answers by blob.kind in a rich county")
            te_town = te._settlement_of(conn, {"parent_settlement_id": town_sid})
            te_city = te._settlement_of(conn, {"parent_settlement_id": city_sid})
            check(
                "K2: trade_engine._settlement_of answers 'Town' for the Town",
                te_town == (town_sid, "Town", multi_cid, 2.5),
                f"got={te_town}",
            )
            check(
                "K2: trade_engine._settlement_of answers 'City' for the City",
                te_city == (city_sid, "City", multi_cid, 2.5),
                f"got={te_city}",
            )

            # K3. econ_catalog._settlement_rank
            print("\nK3. econ_catalog._settlement_rank ranks Town as 'Town' and City as 'City'")
            s_town = {
                "id": town_sid,
                "type": "Settlement",
                "name": town_name or "",
                "blob": t_blob,
            }
            s_city = {
                "id": city_sid,
                "type": "Settlement",
                "name": city_name or "",
                "blob": ci_blob,
            }
            rk_town = ec._settlement_rank(s_town, c_rich)
            rk_city = ec._settlement_rank(s_city, c_rich)
            check(
                "K3: econ_catalog._settlement_rank answers 'Town' for the Town",
                rk_town == "Town",
                f"got={rk_town}",
            )
            check(
                "K3: econ_catalog._settlement_rank answers 'City' for the City",
                rk_city == "City",
                f"got={rk_city}",
            )

            # K4. With `kind` removed from blob, each function falls back to the old wealth rule
            print("\nK4. fallback without blob.kind uses the old county wealth rule")
            t_no_kind = dict(t_blob)
            t_no_kind.pop("kind", None)
            _set_blob(conn, town_sid, json.dumps(t_no_kind))
            s_no_kind = {
                "id": town_sid,
                "type": "Settlement",
                "name": town_name or "",
                "blob": t_no_kind,
            }

            ctx_fallback_rich = venues.settlement_context(conn, town_sid)
            te_fallback_rich = te._settlement_of(conn, {"parent_settlement_id": town_sid})
            rk_fallback_rich = ec._settlement_rank(s_no_kind, c_rich)
            check(
                "K4 (wealth_mult=2.5, no kind): all three fall back to 'City'",
                ctx_fallback_rich == ("City", 2.5)
                and te_fallback_rich == (town_sid, "City", multi_cid, 2.5)
                and rk_fallback_rich == "City",
                f"venues={ctx_fallback_rich} trade={te_fallback_rich} econ={rk_fallback_rich}",
            )

            c_poor = dict(c_rich)
            c_poor["wealth_mult"] = 1.0
            _set_blob(conn, multi_cid, json.dumps(c_poor))
            ctx_fallback_poor = venues.settlement_context(conn, town_sid)
            te_fallback_poor = te._settlement_of(conn, {"parent_settlement_id": town_sid})
            rk_fallback_poor = ec._settlement_rank(s_no_kind, c_poor)
            check(
                "K4 (wealth_mult=1.0, no kind): all three fall back to 'Town'",
                ctx_fallback_poor == ("Town", 1.0)
                and te_fallback_poor == (town_sid, "Town", multi_cid, 1.0)
                and rk_fallback_poor == "Town",
                f"venues={ctx_fallback_poor} trade={te_fallback_poor} econ={rk_fallback_poor}",
            )
        finally:
            _set_blob(conn, multi_cid, orig_cblob)
            _set_blob(conn, town_sid, orig_town_blob)
            _set_blob(conn, city_sid, orig_city_blob)

    # K5. Village answer is unchanged
    print("\nK5. Village answers are unchanged across all three functions")
    v_row = _one(
        conn,
        "MATCH (c:LocationNode {type: 'County'})-[:CONTAINS]->(v:LocationNode) "
        "WHERE v.type = 'Village' "
        "RETURN c.id, c.blob, v.id, v.type, v.name, v.blob ORDER BY c.id, v.id",
    )
    if not v_row:
        skip("K5", "no Village in this world")
    else:
        v_cid, orig_vcblob, vid, _vtype, v_name, orig_vblob = v_row
        try:
            vc_rich = _json(orig_vcblob)
            vc_rich["wealth_mult"] = 2.5
            _set_blob(conn, v_cid, json.dumps(vc_rich))
            v_dict = {
                "id": vid,
                "type": "Village",
                "name": v_name or "",
                "blob": _json(orig_vblob),
            }
            v_ctx = venues.settlement_context(conn, vid)
            v_te = te._settlement_of(conn, {"parent_settlement_id": vid})
            v_rk = ec._settlement_rank(v_dict, vc_rich)
            check(
                "K5: venues.settlement_context answers ('Village', 2.5) for a Village",
                v_ctx == ("Village", 2.5),
                f"got={v_ctx}",
            )
            check(
                "K5: trade_engine._settlement_of answers 'Village' for a Village",
                v_te == (vid, "Village", v_cid, 2.5),
                f"got={v_te}",
            )
            check(
                "K5: econ_catalog._settlement_rank answers 'Village' for a Village",
                v_rk == "Village",
                f"got={v_rk}",
            )
        finally:
            _set_blob(conn, v_cid, orig_vcblob)


def main():
    print("=== town kind probe ===")
    db_dir = world_paths.db_file()
    db = kuzu.Database(db_dir)
    conn = kuzu.Connection(db)
    try:
        run_probe(conn)
    finally:
        del conn
        db.close()
    print(f"\n=== {PASS} passed, {FAIL} failed ===")
    sys.exit(0 if FAIL == 0 else 1)


if __name__ == "__main__":
    main()
