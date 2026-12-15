"""
perf_deeds_bench.py - MEASURE the deed read paths (queries + ms per call). A bench, not a
probe: named *_bench so run_probes.py (which runs every *_probe.py
with no arguments) leaves it alone.
on a COPY of a booted world seeded with ~14 days of off-screen deeds.
Not a pass/fail probe and not in the runner: a timing script.

    python backend/db/perf_deeds_bench.py --src <booted world.kuzu> \
        --work <scratch dir> [--out outputs.json] [--cmp outputs.json]

--out writes every rendered output (for the before/after byte-identity
check); --cmp compares this run's outputs to a saved file and exits 1 on any
difference. The seeded copy lives at <work>/seeded/world.kuzu and is reused,
so before/after runs read the same data. NEVER point --src at a live world.
"""
import argparse
import json
import os
import shutil
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))

import kuzu  # noqa: E402


class Counting:
    """Connection proxy that counts execute() calls and their time."""

    def __init__(self, conn):
        self._c = conn
        self.n = 0
        self.t = 0.0

    def execute(self, *a, **k):
        t0 = time.perf_counter()
        try:
            return self._c.execute(*a, **k)
        finally:
            self.t += time.perf_counter() - t0
            self.n += 1

    def __getattr__(self, name):
        return getattr(self._c, name)

    def reset(self):
        self.n, self.t = 0, 0.0


def measure(conn, label, fn, reps=3):
    best = None
    out = None
    for _ in range(reps):
        conn.reset()
        t0 = time.perf_counter()
        out = fn()
        ms = (time.perf_counter() - t0) * 1000
        row = (conn.n, ms)
        if best is None or ms < best[1]:
            best = row
    print(f"{label:<58} {best[0]:>6} q {best[1]:>9.1f} ms")
    return out, best


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--src", required=True)
    ap.add_argument("--work", required=True)
    ap.add_argument("--out")
    ap.add_argument("--cmp")
    ap.add_argument("--days", type=int, default=14)
    a = ap.parse_args()

    seeded_dir = os.path.join(a.work, "seeded")
    seeded = os.path.join(seeded_dir, "world.kuzu")
    os.makedirs(seeded_dir, exist_ok=True)
    os.environ["SOVEREIGN_WORLD_DIR"] = seeded_dir
    os.environ.setdefault("SOVEREIGN_NO_LLM", "1")
    fresh = not os.path.exists(seeded)
    if fresh:
        shutil.copyfile(a.src, seeded)

    from db import deeds, justice_engine as je, off_screen_engine as oe
    db = kuzu.Database(seeded)
    raw = kuzu.Connection(db)
    conn = Counting(raw)
    je.configure(raw)
    deeds.configure(raw)
    oe.configure(raw)

    def one(q, p=None):
        r = raw.execute(q, p or {})
        return r.get_next() if r.has_next() else None

    pid = one("MATCH (p:Character) WHERE 'Player' IN p.roles "
              "RETURN p.id ORDER BY p.id")[0]
    g = one("MATCH (g:GameState) RETURN g.current_date")[0]
    d0 = g.toordinal()
    results = {}

    if fresh:
        oe._save_state(raw, {"day": d0})
        print(f"seeding {a.days} off-screen days from ordinal {d0} ...")
        for d in range(d0 + 1, d0 + a.days + 1):
            oe.daily_pass(raw, d)
        # a long game: one gossip who knows 60 deeds, the lord who knows 120
        dids = [r[0] for r in _all(raw, "MATCH (d:Deed) RETURN d.id "
                                        "ORDER BY d.id")]
        heavy = one("MATCH (c:Character)-[k:KNOWS_DEED]->(:Deed) "
                    "RETURN c.id, count(k) AS n ORDER BY n DESC, c.id "
                    "LIMIT 1")[0]
        mn = deeds._now(raw)
        for i, did in enumerate(dids[:60]):
            deeds.learn(raw, heavy, did, "told", mn - i, feel=False,
                        queue=False)
        for i, did in enumerate(dids[:120]):
            deeds.learn(raw, pid, did, "told", mn - i, feel=False,
                        queue=False)
        raw.execute("CHECKPOINT")
        n = one("MATCH (:Character)-[k:KNOWS_DEED]->(:Deed) RETURN count(k)")[0]
        nd = one("MATCH (d:Deed) RETURN count(d)")[0]
        print(f"seeded: {nd} deeds, {n} KNOWS_DEED")
    else:
        n = one("MATCH (:Character)-[k:KNOWS_DEED]->(:Deed) RETURN count(k)")[0]
        nd = one("MATCH (d:Deed) RETURN count(d)")[0]
        print(f"reusing seeded copy: {nd} deeds, {n} KNOWS_DEED")

    # sample souls: the three with the most known deeds (and the player)
    rows = []
    res = raw.execute("MATCH (c:Character)-[k:KNOWS_DEED]->(d:Deed) "
                      "RETURN c.id, count(k) AS n ORDER BY n DESC, c.id "
                      "LIMIT 3")
    while res.has_next():
        rows.append(res.get_next())
    print("heaviest knowers:", rows)
    now = deeds._now(raw)

    print(f"\n{'call':<58} {'queries':>8} {'ms':>11}")
    for cid, cnt in rows:
        out, _ = measure(conn, f"known_lines({cid[:8]}.. {cnt} known)",
                         lambda: deeds.known_lines(conn, cid, (), "", now))
        results[f"known_lines:{cid}"] = out
        out, _ = measure(
            conn, f"known_lines +talk ({cid[:8]}..)",
            lambda: deeds.known_lines(conn, cid, (), "tell me of the "
                                      "theft and the murder", now))
        results[f"known_lines_talk:{cid}"] = out
        out, _ = measure(conn, f"known_block({cid[:8]}..)",
                         lambda: deeds.known_block(conn, cid, (), "", now))
        results[f"known_block:{cid}"] = out

    # the batched stake equals the per-call stake, deed for deed
    if hasattr(deeds, "warm_stake_memo"):
        bad = 0
        tot = 0
        for cid, _cnt in rows:
            ds = [d for d in deeds.known_by(raw, cid, limit=200)
                  if d.get("via") != "did"]
            invs = deeds.involved_bulk(raw, [d["id"] for d in ds])
            memo = deeds.warm_stake_memo(raw, cid, [(d, invs[d["id"]])
                                                    for d in ds])
            for d in ds:
                tot += 1
                if deeds.stake_of(raw, cid, d) != deeds.stake_of(
                        raw, cid, d, invs[d["id"]], memo):
                    bad += 1
        print(f"stake_of memo vs plain: {tot} deeds, {bad} differ")
        if bad:
            sys.exit(1)

    import justice_api
    justice_api.configure(conn)
    out, _ = measure(conn, "justice_api.player_deeds(player)",
                     lambda: justice_api.player_deeds(conn, pid))
    results["player_deeds"] = out
    # dossier for the doers of the lord's most-known deeds
    docs = []
    res = raw.execute(
        "MATCH (p:Character {id: $p})-[k:KNOWS_DEED]->(d:Deed)"
        "<-[r:INVOLVED_IN]-(c:Character) WHERE r.role = 'actor' "
        "AND k.via <> 'did' AND c.id <> $p "
        "RETURN c.id, count(d) AS n ORDER BY n DESC, c.id LIMIT 3",
        {"p": pid})
    while res.has_next():
        docs.append(res.get_next())
    for cid, cnt in docs:
        out, _ = measure(conn, f"deeds_for_dossier({cid[:8]}.. {cnt} deeds)",
                         lambda: justice_api.deeds_for_dossier(conn, pid, cid))
        results[f"dossier:{cid}"] = out

    from db import char_query
    recs = [{"id": r[0]} for r in _all(raw, "MATCH (c:Character) "
                                            "RETURN c.id ORDER BY c.id")]
    _, _ = measure(conn, f"char_query.attach_secrets (all {len(recs)} souls)",
                   lambda: char_query.attach_secrets(conn, recs))
    results["attach_secrets"] = [r.get("secret") for r in recs]

    # off_screen: a 7-day catch-up on a scratch copy of the SEEDED world
    if not a.cmp:
        jump_dir = os.path.join(a.work, "jump")
        shutil.rmtree(jump_dir, ignore_errors=True)
        os.makedirs(jump_dir)
        raw.execute("CHECKPOINT")
        raw.close()
        db.close()
        jp = os.path.join(jump_dir, "world.kuzu")
        shutil.copyfile(seeded, jp)
        jdb = kuzu.Database(jp)
        jraw = kuzu.Connection(jdb)
        jc = Counting(jraw)
        oe.configure(jraw)
        st = oe._load_state(jraw)
        base = int(st.get("day") or d0)
        t0 = time.perf_counter()
        stats = oe.daily_pass(jc, base + 7)
        ms = (time.perf_counter() - t0) * 1000
        print(f"{'off_screen_engine.daily_pass 7-day catch-up':<58} "
              f"{jc.n:>6} q {ms:>9.1f} ms   {stats}")
        jraw.close()
        jdb.close()
        shutil.rmtree(jump_dir, ignore_errors=True)

    blob = json.dumps(results, sort_keys=True, default=str, indent=1)
    if a.out:
        with open(a.out, "w", encoding="utf-8") as f:
            f.write(blob)
        print("outputs written:", a.out)
    if a.cmp:
        with open(a.cmp, encoding="utf-8") as f:
            ref = f.read()
        same = ref == blob
        print("BYTE-IDENTICAL to reference:" , same)
        sys.exit(0 if same else 1)


def _all(conn, q):
    res = conn.execute(q)
    out = []
    while res.has_next():
        out.append(res.get_next())
    return out


if __name__ == "__main__":
    main()
