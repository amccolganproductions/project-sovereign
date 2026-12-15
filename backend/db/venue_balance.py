"""The tavern habit's balance report (Living Inn C1) — not a probe, a table.

Copies a world, materialises a few villages, towns and cities in the COPY
(the same db/generate_on_demand path a first visit takes — placeholders only,
no LLM), and prints, per settlement, the share of its grown-ups sitting in a
tavern at 19:00 on an ordinary evening, a market day and a feast night of the
place's main faith — through venue_life.tonight_for_settlement, the very
function the tick seats people by (capacity included). Also the sheeted vs
thin headcounts that decided whether thin residents drink.

    backend\\.venv\\Scripts\\python.exe backend\\db\\venue_balance.py [world.kuzu or world dir]
        [--villages N] [--towns N] [--cities N]

With no world argument: SOVEREIGN_PROBE_SRC_DB, else the probe testbed world
(backend/db/probe_testbed.json in the main checkout). Never opens the source
in place (Kuzu law 7): everything runs on a copy under
SOVEREIGN_PROBE_WORK_DIR or a temp dir.
"""
import argparse
import datetime
import json
import os
import shutil
import sys
import tempfile

_BACKEND = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
if _BACKEND not in sys.path:
    sys.path.insert(0, _BACKEND)

TARGET_ORDINARY = (0.05, 0.12)
SAMPLE_MINUTE = 19 * 60


def _main_checkout():
    from db.scenario_harness import find_main_checkout
    return find_main_checkout(os.path.dirname(os.path.abspath(__file__)))


def _source_db(arg):
    if arg:
        p = os.path.abspath(arg)
        return p if p.endswith(".kuzu") else os.path.join(p, "world.kuzu")
    env = os.environ.get("SOVEREIGN_PROBE_SRC_DB")
    if env:
        return env
    main = _main_checkout()
    tb = os.path.join(main, "backend", "db", "probe_testbed.json")
    with open(tb, encoding="utf-8") as f:
        wid = json.load(f)["world_id"]
    return os.path.join(main, "backend", "worlds", wid, "world.kuzu")


def _rows(conn, q, p=None):
    r = conn.execute(q, p or {})
    out = []
    while r.has_next():
        out.append(r.get_next())
    return out


def _adults(conn, sid, day):
    from db import venue_life
    from db.ages import ADULT_AGE
    souls = venue_life._souls_of(conn, [sid])
    sheeted = sum(1 for s in souls if not s["thin"])
    thin = sum(1 for s in souls if s["thin"])
    adults = sum(1 for s in souls
                 if (venue_life._age_on(s["dob"], day) or 0) >= ADULT_AGE)
    return adults, sheeted, thin


def _at_19(conn, sid, day):
    from db import venue_life
    tn = venue_life.tonight_for_settlement(conn, sid, day)
    return sum(1 for e in tn.values() if venue_life.in_window(e, SAMPLE_MINUTE))


def _dates(conn, sid, start, n_days):
    """(ordinary, market, feast) date lists for this settlement over n_days."""
    from db import venue_life
    from db.schedule_model import _is_market_day
    faith = venue_life._main_faith(conn, sid)
    ordinary, market, feast = [], [], []
    for k in range(n_days):
        d = start + datetime.timedelta(days=k)
        mk = _is_market_day(sid, d)
        fs = venue_life._feast_today(faith, d)
        if fs and not mk:
            feast.append(d)
        elif mk and not fs:
            market.append(d)
        elif not mk and not fs and not venue_life._service_eve(faith, d):
            ordinary.append(d)
    return ordinary, market, feast, faith


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("world", nargs="?")
    ap.add_argument("--villages", type=int, default=3)
    ap.add_argument("--towns", type=int, default=3)
    ap.add_argument("--cities", type=int, default=1)
    ap.add_argument("--ordinary-days", type=int, default=21)
    args = ap.parse_args()

    src = _source_db(args.world)
    work = os.environ.get("SOVEREIGN_PROBE_WORK_DIR") or tempfile.mkdtemp(prefix="venue_balance_")
    work = os.path.join(work, "venue_balance_world")
    os.makedirs(work, exist_ok=True)
    dst = os.path.join(work, "world.kuzu")
    for suf in ("", ".wal"):
        if os.path.exists(src + suf):
            shutil.copyfile(src + suf, dst + suf)
    os.environ["SOVEREIGN_WORLD_DIR"] = work    # layouts land in the copy
    print(f"[balance] source {src}\n[balance] copy   {dst}")

    import kuzu
    db = kuzu.Database(dst)
    conn = kuzu.Connection(db)
    try:
        from db import schema
        schema.ensure_migrations(conn)
    except Exception as exc:
        print(f"[balance] migrations skipped: {exc}")

    from db import venue_life
    from db import venues
    from db.generate_on_demand import ensure_settlement_layout

    g = _rows(conn, "MATCH (g:GameState) RETURN g.current_date")
    start = g[0][0] if g and g[0][0] else datetime.date(1066, 3, 1)

    # Pick settlements to materialise: the populous end of each kind.
    setts = _rows(conn, "MATCH (s:LocationNode) WHERE s.type IN ['Settlement','Village'] "
                        "RETURN s.id, s.name, s.type, s.blob ORDER BY s.id")
    have = {r[0] for r in _rows(conn, "MATCH (s:LocationNode)-[:CONTAINS]->(b:LocationNode) "
                                      "WHERE s.type IN ['Settlement','Village'] "
                                      "AND b.type = 'Structure' RETURN DISTINCT s.id")}
    want = {"Village": args.villages, "Town": args.towns, "City": args.cities}
    picked = []
    for sid, name, stype, _blob in setts:
        kind, _mult = venues.settlement_context(conn, sid)
        if sid in have:
            picked.append((sid, name, kind, "already built"))
            continue
        if want.get(kind, 0) > 0:
            want[kind] -= 1
            try:
                ensure_settlement_layout(conn, sid)
                picked.append((sid, name, kind, "materialised in the copy"))
            except Exception as exc:
                print(f"[balance] could not materialise {name}: {exc}")
    venue_life.reset_caches()

    print()
    hdr = (f"{'settlement':28} {'kind':8} {'taverns':>7} {'seats':>5} {'sheeted':>7} "
           f"{'thin':>5} {'adults':>6} | {'ordinary':>9} {'market':>9} {'feast':>9}")
    print(hdr)
    print("-" * len(hdr))
    bands = {}
    for sid, name, kind, how in picked:
        adults, sheeted, thin = _adults(conn, sid, start)
        own = venue_life.world_venues(conn)["by_settlement"].get(sid) or []
        cands = venue_life.candidate_venues(conn, sid)
        seats = sum(min(v["seats"], venue_life._room_cap() - venue_life.STAFF_RESERVE)
                    for v in cands)
        ordinary, market, feast, faith = _dates(conn, sid, start, 120)
        ordinary = ordinary[:args.ordinary_days]
        market = market[:6]
        feast = feast[:4]

        def share(dates):
            if not dates or not adults:
                return None
            return sum(_at_19(conn, sid, d) for d in dates) / (len(dates) * adults)

        o, m, f = share(ordinary), share(market), share(feast)
        fmt = lambda x: "    -    " if x is None else f"{x * 100:8.1f}%"
        print(f"{name[:28]:28} {kind:8} {len(own) or ('inn' if cands else 0)!s:>7} "
              f"{seats:>5} {sheeted:>7} {thin:>5} {adults:>6} | {fmt(o)} {fmt(m)} {fmt(f)}")
        b = bands.setdefault(kind, {"o": [], "m": [], "f": []})
        for k, v in (("o", o), ("m", m), ("f", f)):
            if v is not None:
                b[k].append(v)
    print()
    print("By kind (mean of the settlements above):")
    for kind in ("Village", "Town", "City"):
        b = bands.get(kind)
        if not b:
            continue
        mean = lambda xs: (sum(xs) / len(xs) * 100) if xs else float("nan")
        print(f"  {kind:8} ordinary {mean(b['o']):5.1f}%   market {mean(b['m']):5.1f}%   "
              f"feast {mean(b['f']):5.1f}%")
    print(f"\nTarget for an ordinary evening: {TARGET_ORDINARY[0] * 100:.0f}-"
          f"{TARGET_ORDINARY[1] * 100:.0f}% of adults (at 19:00, after capacity).")
    conn.close()
    db.close()


if __name__ == "__main__":
    main()
