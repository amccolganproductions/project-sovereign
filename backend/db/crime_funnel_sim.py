"""
crime_funnel_sim.py - a MEASURING TOOL (not a probe, asserts nothing): how many crimes does the
headless daily pass mint over a span, and how many of them reach the lord and a court?

    "<main>/backend/.venv/Scripts/python.exe" backend/db/crime_funnel_sim.py
    env SOVEREIGN_FUNNEL_DAYS (default 180)

SAFETY: never opens a live world. The source is chosen by run_probes.select_world_db (probe_testbed.json,
--world-less), BOOTED and cached by run_probes.boot_master (a child process on a temp copy), and then
COPIED into a scratch dir (backend/db/sovereign_probe_run_funnel_*, git-ignored); only the copy is
opened, and the scratch dir is deleted at the end (finally block). No LLM (SOVEREIGN_NO_LLM).

HOW: tick_engine.run_day_passes day by day (as balance_sim does), the Kuzu database reopened every 30
days (world fold). Because the headless pass never calls the pulse-driven daily word, this script calls
daily_word.pass_ once a day at 12:00 (the game does it on the pulse), so lord_told / chancellor_took
mean what they mean in play. State is polled daily (CaseNode states change in place, so only a daily
poll sees "ever reached"); deeds are snapshotted monthly. All Cypher is read-only, no EXISTS.

CAVEATS PRINTED WITH THE TABLE: crimes chosen by the LLM in the lord's own keep (idle_engine) and the
live-town cutpurse (pulse-driven) do not occur headless; a case that passes two states inside one day
is seen only in its day-end state.
"""
import datetime
import gc
import json
import os
import shutil
import statistics
import sys
import tempfile
import time
from collections import Counter, defaultdict

HERE = os.path.dirname(os.path.abspath(__file__))
BACKEND = os.path.dirname(HERE)
sys.path.insert(0, BACKEND)
os.environ["SOVEREIGN_NO_LLM"] = "1"

DAYS = int(os.environ.get("SOVEREIGN_FUNNEL_DAYS", "180"))
LATER = ("accused", "bound_over", "tried", "settled", "moot", "lapsed")
ALL_STATES = ("inquiry", "grievance") + LATER


def rows(conn, q, p=None):
    res = conn.execute(q, p or {})
    out = []
    while res.has_next():
        out.append(res.get_next())
    return out


def chunks(seq, n=400):
    seq = list(seq)
    for i in range(0, len(seq), n):
        yield seq[i:i + n]


def mkey(day_ord):
    d = datetime.date.fromordinal(int(day_ord))
    return f"{d.year:04d}-{d.month:02d}"


def table(title, head, body):
    w = [max(len(str(r[i])) for r in [head] + body) for i in range(len(head))]
    out = ["", title, "  ".join(str(h).ljust(w[i]) for i, h in enumerate(head)),
           "  ".join("-" * x for x in w)]
    out += ["  ".join(str(c).ljust(w[i]) for i, c in enumerate(r)) for r in body]
    return out


def crime_deed_ids(conn):
    """Crime deeds: a crime_key, not a rumour (a rumour is a claim about a deed, not a deed)."""
    return {r[0] for r in rows(conn, "MATCH (d:Deed) WHERE d.crime_key <> '' "
                                     "AND coalesce(d.rumour, false) = false RETURN d.id")}


def case_snapshot(conn):
    """id -> (state, crime, deed_id, county_id, flags from detail)."""
    out = {}
    for cid, st, crime, did, co, det in rows(
            conn, "MATCH (k:CaseNode) RETURN k.id, k.state, k.crime, k.deed_id, k.county_id, k.detail"):
        try:
            d = json.loads(det or "{}") or {}
        except Exception:
            d = {}
        out[cid] = (st or "", crime or "", did or "", co or "",
                    {"cold": "cold_since" in d, "chan": bool(d.get("chancellor_took")),
                     "told": bool(d.get("lord_told"))})
    return out


def main():
    from db import run_probes as rp
    from db import balance_sim as bs
    here, main_checkout, python_exe, worlds_dir = rp.locate_main_and_paths()
    src_db, wid = rp.select_world_db(here, main_checkout, worlds_dir)
    cache_root = os.path.join(main_checkout, "backend", "db", ".probe_cache")
    scratch = tempfile.mkdtemp(prefix="sovereign_probe_run_funnel_", dir=here)
    t_wall = time.time()
    lines = []
    try:
        master_db, label = rp.boot_master(python_exe, BACKEND, src_db, cache_root,
                                          fallback_dir=os.path.join(scratch, "_master"))
        wdir = os.path.join(scratch, "world")
        os.makedirs(wdir)
        dst = os.path.join(wdir, "world.kuzu")
        shutil.copyfile(master_db, dst)
        if os.path.exists(master_db + ".wal"):
            shutil.copyfile(master_db + ".wal", dst + ".wal")
        os.environ["SOVEREIGN_WORLD_DIR"] = wdir
        assert os.path.normcase(os.path.abspath(dst)) != os.path.normcase(os.path.abspath(src_db))
        print(f"[funnel] world {wid} ({label}); working copy {dst}", flush=True)
        bs._hold_awake()

        import kuzu_stmt_cache
        kuzu_stmt_cache.install()
        conn = bs.ReopenableConn(dst)
        sim = object.__new__(bs.Sim)
        sim.configure_engines(conn)
        import tick_engine
        import justice_api
        justice_api.configure(conn)       # daily_word reads the lord's ground through it
        from db import daily_word, recognition, word

        start = bs.date_of(rows(conn, "MATCH (g:GameState) RETURN g.current_date")[0][0])
        pid = word.player_id(conn)
        seat = word.seat_of(conn, pid) if pid else None
        mine = set(recognition.seat_counties(conn, pid)) if pid else set()
        base_deeds = crime_deed_ids(conn)
        base_cases = set(case_snapshot(conn))
        deed_first_month = {}
        case_info = {}      # id -> dict(first, first_day, seen{state: day}, cold, chan, told, told_day, kind, deed)
        open_at_month_end = {}
        word_runs = word_told = 0
        t0 = time.time()
        for i in range(1, DAYS + 1):
            day = start + datetime.timedelta(days=i)
            conn.execute("MATCH (g:GameState) SET g.current_date = $d, g.current_time = 480",
                         {"d": day})
            try:
                tick_engine.run_day_passes(day.toordinal(), [])
            except Exception as exc:
                print(f"[funnel] run_day_passes raised on {day}: {exc!r}")
            try:
                word_runs += 1
                if daily_word.pass_(conn, [], day.toordinal() * 1440 + 12 * 60):
                    word_told += 1
            except Exception as exc:
                print(f"[funnel] daily_word raised on {day}: {exc!r}")
                if word_runs == 1:
                    import traceback
                    traceback.print_exc()
            for cid, (st, crime, did, co, fl) in case_snapshot(conn).items():
                if cid in base_cases:
                    continue
                c = case_info.setdefault(cid, {"first": st, "first_day": i, "seen": {}, "cold": False,
                                               "chan": False, "told": False, "kind": crime, "deed": did})
                c["seen"].setdefault(st, i)
                c["cold"] |= fl["cold"]
                c["chan"] |= fl["chan"]
                if fl["told"] and not c["told"]:
                    c["told"], c["told_day"] = True, i
                c["state"] = st
            last = (day + datetime.timedelta(days=1)).month != day.month
            if last or i == DAYS:
                k = mkey(day.toordinal())
                for d in crime_deed_ids(conn) - base_deeds:
                    deed_first_month.setdefault(d, k)
                open_at_month_end[k] = sum(1 for c in case_info.values()
                                           if c.get("state") in ("inquiry", "grievance", "accused", "bound_over", "tried"))
                print(f"[funnel] {day} {time.time() - t0:.0f}s  deeds so far {len(deed_first_month)}"
                      f" cases {len(case_info)}", flush=True)
            if i % 30 == 0:
                conn.reopen()

        # ---- deeds ----
        new = sorted(deed_first_month)
        deed = {}
        for ch in chunks(new):
            for did, kind, ck, org, plc, fort, co, mn, tr in rows(
                    conn, "MATCH (d:Deed) WHERE d.id IN $ids RETURN d.id, d.kind, d.crime_key, d.origin, "
                          "d.place_id, d.fort_id, d.county_id, d.minute, d.trail_data", {"ids": ch}):
                deed[did] = {"kind": kind or ck, "origin": org or "(none)", "place": plc, "fort": fort,
                             "county": co, "minute": int(mn or 0), "trail": bool(tr), "doer": False}
        for ch in chunks(new):
            for did, role in rows(conn, "MATCH (c:Character)-[r:INVOLVED_IN]->(d:Deed) WHERE d.id IN $ids "
                                        "RETURN d.id, r.role", {"ids": ch}):
                if role == "actor" and did in deed:
                    deed[did]["doer"] = True
        learned = {}        # deed -> (via, minute)
        for ch in chunks(new):
            for did, via, mn in rows(conn, "MATCH (c:Character {id: $p})-[k:KNOWS_DEED]->(d:Deed) "
                                           "WHERE d.id IN $ids RETURN d.id, k.via, k.minute",
                                     {"p": pid, "ids": ch}):
                if did not in learned or int(mn or 0) < learned[did][1]:
                    learned[did] = (via or "(none)", int(mn or 0))
        # the lord's own doings are not "reaching" him
        for did, v in deed.items():
            if (v["place"] and v["place"] == seat) or (v["fort"] and v["fort"] == seat):
                v["where"] = "own settlement"
            elif v["county"] in mine:
                v["where"] = "elsewhere in his counties"
            elif v["county"]:
                v["where"] = "outside his realm"
            else:
                v["where"] = "county not recorded"
            v["lag"] = (max(0, (learned[did][1] - v["minute"]) / 1440.0) if did in learned else None)
        WHERES = ("own settlement", "elsewhere in his counties", "outside his realm", "county not recorded")

        lines.append(f"CRIME FUNNEL  world {wid}  {DAYS} days from {start}  pid {pid}  seat {seat}  "
                     f"his counties {sorted(mine)}")
        lines.append(f"Caveats: headless daily pass, NO LLM: crimes from model-chosen idle turns in the lord's "
                     f"own keep (idle_engine) and the pulse-driven cutpurse / key-ring do not occur here. "
                     f"daily_word.pass_ called by this script once a day at 12:00 ({word_told} of {word_runs} "
                     f"calls returned a word). Cases are polled daily: a case that moves twice inside a day "
                     f"shows its day-end state. 'Where' is judged by deed.place_id/fort_id = his seat, "
                     f"else deed.county_id in his seat counties. A deed whose doer is unknown = no actor "
                     f"INVOLVED_IN edge. Case 'reached state' counts only cases first seen during the span.")
        lines.append(f"Crime deeds present at start: {len(base_deeds)}; new in span: {len(new)}")

        def agg(keyfn, title, head0):
            g = defaultdict(list)
            for did, v in deed.items():
                g[keyfn(v)].append(did)
            body = []
            for k in sorted(g, key=lambda x: -len(g[x])):
                ids = g[k]
                w = Counter(deed[d]["where"] for d in ids)
                body.append([k, len(ids)] + [w.get(x, 0) for x in WHERES] +
                            [sum(1 for d in ids if not deed[d]["doer"]),
                             sum(1 for d in ids if deed[d]["trail"]),
                             sum(1 for d in ids if d in learned)])
            tot = ["TOTAL", len(deed)] + [sum(1 for v in deed.values() if v["where"] == x) for x in WHERES] + \
                  [sum(1 for v in deed.values() if not v["doer"]), sum(1 for v in deed.values() if v["trail"]),
                   len(learned)]
            return table(title, [head0, "minted", "own settl.", "his counties", "outside realm", "no county",
                                 "doer unknown", "has trail", "lord knows"], body + [tot])
        lines += agg(lambda v: v["kind"], "1-3. Crime deeds by kind", "kind")
        lines += agg(lambda v: v["origin"], "1-3. Crime deeds by origin (Deed.origin; '(none)' = unrecorded)",
                     "origin")

        vias = defaultdict(list)
        for did, (via, _m) in learned.items():
            vias[via].append(deed[did]["lag"])
        body = []
        for via, lags in sorted(vias.items(), key=lambda kv: -len(kv[1])):
            body.append([via, len(lags), f"{statistics.median(lags):.1f}", f"{max(lags):.1f}"])
        alll = [deed[d]["lag"] for d in learned]
        if alll:
            body.append(["ALL", len(alll), f"{statistics.median(alll):.1f}", f"{max(alll):.1f}"])
        lines += table("3. How the lord (KNOWS_DEED from the player) came to know, days after the deed",
                       ["via", "deeds", "median days", "max days"], body)

        # ---- cases ----
        firsts = Counter(c["first"] for c in case_info.values())
        lines += table("4. CaseNodes minted in the span, by first state seen",
                       ["state", "cases"], [[s, firsts.get(s, 0)] for s in ALL_STATES if firsts.get(s)] +
                       [["TOTAL", len(case_info)]])
        reached = Counter(s for c in case_info.values() for s in c["seen"])
        final = Counter(c.get("state") for c in case_info.values())
        lines += table("4. Cases that reached each state (ever seen at a daily poll) / sitting there at the end",
                       ["state", "ever reached", "final state"],
                       [[s, reached.get(s, 0), final.get(s, 0)] for s in ALL_STATES])
        ck = defaultdict(Counter)
        for c in case_info.values():
            ck[c["kind"] or "(blank)"][c["first"]] += 1
        lines += table("4. Cases by crime and first state", ["crime", "cases"] + list(ALL_STATES[:2]) + list(LATER),
                       [[k, sum(v.values())] + [v.get(s, 0) for s in ALL_STATES] for k, v in
                        sorted(ck.items(), key=lambda kv: -sum(kv[1].values()))])
        lines += table("4. Case flags (ever set during the span)", ["what", "cases"], [
            ["inquiries marked cold (detail.cold_since)", sum(c["cold"] for c in case_info.values())],
            ["chancellor took (detail.chancellor_took)", sum(c["chan"] for c in case_info.values())],
            ["lord told (detail.lord_told: daily word, a letter, or any word door)",
             sum(c["told"] for c in case_info.values())],
            ["daily word calls that returned a word", f"{word_told} of {word_runs}"]])
        told_lag = [c["told_day"] - c["first_day"] for c in case_info.values() if c["told"]]
        if told_lag:
            lines.append(f"  lord_told first seen {statistics.median(told_lag):.1f} days (median), "
                         f"{max(told_lag)} max after the case was first seen (daily resolution)")

        # ---- months ----
        keys = sorted(set(deed_first_month.values()) | set(open_at_month_end))
        body = []
        for k in keys:
            ids = [d for d, m in deed_first_month.items() if m == k]
            realm = [d for d in ids if deed[d]["where"] in WHERES[:2]]
            nl = sum(1 for d, (v, mn) in learned.items() if mkey(mn // 1440) == k)
            body.append([k, len(ids), len(realm), nl, open_at_month_end.get(k, "")])
        lines += table("5. Per game month (deeds are bucketed by the month the snapshot first saw them)",
                       ["month", "new crimes (all)", "new in his realm", "learned by lord (any deed, by month "
                        "learned)", "open cases at month end"], body)
        lines.append("")
        lines.append(f"not measured: crimes the headless pass cannot make (see caveats); which seeding path "
                     f"a deed came from beyond Deed.origin/kind (no path field is stored); case history "
                     f"within a day.  Wall {time.time() - t_wall:.0f}s (sim {time.time() - t0:.0f}s).")
        conn.close()
    finally:
        text = "\n".join(lines)
        print(text)
        try:
            out = os.path.join(os.path.dirname(BACKEND), "logs", "funnel")
            os.makedirs(out, exist_ok=True)
            with open(os.path.join(out, f"crime_funnel_{DAYS}d.txt"), "w", encoding="utf-8") as f:
                f.write(text + "\n")
        except Exception as exc:
            print(f"[funnel] could not write the log: {exc!r}")
        gc.collect()
        shutil.rmtree(scratch, ignore_errors=True)
        print(f"[funnel] scratch deleted: {not os.path.exists(scratch)}")


if __name__ == "__main__":
    main()
