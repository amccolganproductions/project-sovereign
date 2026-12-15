"""
span_memory_probe.py - what a soul remembers of a span's pursuit (user 11-03: "X was flirting
with you this week and you didn't mind it ... or first person").

Checks: a FAILED week of the lord's flirting is remembered by its target, in the first person,
saying what was done and that it was not welcome; the lord keeps his own memory of it; the
outcome is the NET of the span's beats (a failure then a triumph reads as landed); the hunt's
companions are remembered (the table said "companions", the code "companion" - they never were);
one memory per soul per span; the stretch reads 'for a week' / 'for a month'.

    backend\\.venv\\Scripts\\python.exe backend\\db\\run_probes.py --probe span_memory_probe
"""
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

if not os.environ.get("SOVEREIGN_WORLD_DIR"):
    print("REFUSING to run: SOVEREIGN_WORLD_DIR unset - use run_probes.py "
          "(the live world must never be opened by a probe).")
    sys.exit(2)

os.environ.setdefault("SOVEREIGN_NO_LLM", "1")
os.environ.setdefault("SOVEREIGN_ACCOST_P", "0")
os.environ.setdefault("SOVEREIGN_INTRO_DONE", "1")

PASSED, FAILED = [], []


def check(name, cond, detail=""):
    (PASSED if cond else FAILED).append(name)
    print(("PASS " if cond else "FAIL ") + name
          + (f" - {detail}" if detail and not cond else ""), flush=True)


def _mems(conn, cid):
    r = conn.execute("MATCH (c:Character {id: $c})-[:HAS_MEMORY]->(m:MemoryNode) "
                     "RETURN m.subjective_summary", {"c": cid})
    out = []
    while r.has_next():
        out.append(str(r.get_next()[0] or ""))
    return out


def main_():
    import main as m
    from db import span_engine, span_pursuits as sp

    conn = m.conn
    pid = span_engine.player_id(conn)
    span_engine.ensure_schema(conn)
    fort = sp._lord_fort_id(conn, pid)
    souls = [c for c in sp._fort_souls(conn, fort) if c != pid]
    check("0.1 a fort with souls to aim at", len(souls) >= 4, str(len(souls)))
    if len(souls) < 4:
        return _end()
    tofa, nett, comp, other = souls[0], souls[1], souls[2], souls[3]
    lord_name = sp._char_raw_name(conn, pid)
    tofa_name = sp._char_raw_name(conn, tofa)
    day = int(conn.execute("MATCH (g:GameState) RETURN g.current_date").get_next()[0].toordinal())
    now = day * 1440 + 600

    def beat(pur, target, band, companions=None):
        return {"actor": pid, "actor_is_lord": True, "pursuit": pur, "actual_pursuit": pur,
                "target": target, "band": band, "companions": companions or []}

    # ---- 1. a failed week of flirting
    before_t, before_l = _mems(conn, tofa), _mems(conn, pid)
    span = {"id": "sp_mem_probe1", "days": 7, "start_day": day - 7, "lord_id": pid, "fort_id": fort,
            "beat_log": [beat("flirt", tofa, "failure"),
                         beat("hunt", "", "mixed", companions=[comp])]}
    n = sp.write_span_memories(conn, pid, span, now)
    new_t = [x for x in _mems(conn, tofa) if x not in before_t]
    new_l = [x for x in _mems(conn, pid) if x not in before_l]
    check("1.1 the target remembers a failed week (it was never written)", len(new_t) == 1, str(new_t))
    t_line = new_t[0] if new_t else ""
    check("1.2 first person, what was done, and not welcome",
          t_line.startswith(f"{lord_name} was flirting with me for a week between ")
          and t_line.endswith("and I did not welcome it."), t_line)
    check("1.3 the lord keeps his own memory of it", len(new_l) == 1
          and new_l[0].startswith(f"I flirted with {tofa_name} for a week between ")
          and new_l[0].endswith(f"and {tofa_name} cooled toward me."), str(new_l))
    new_c = [x for x in _mems(conn, comp)]
    check("1.4 the hunt's companion remembers it (the 'companions' key never matched)",
          any(x.startswith(f"I rode out on {lord_name}'s hunt between ") for x in new_c), str(new_c[-3:]))
    check("1.5 every line is a whole sentence with no unfilled slot",
          all(x.endswith(".") and "{" not in x for x in new_t + new_l), str(new_t + new_l))
    check("1.6 the writer counts what it wrote", n >= 3, str(n))

    # ---- 2. the net of a month: a failure then a triumph reads as landed
    before = _mems(conn, nett)
    span2 = {"id": "sp_mem_probe2", "days": 30, "start_day": day - 30, "lord_id": pid, "fort_id": fort,
             "beat_log": [beat("befriend", nett, "failure"), beat("befriend", nett, "triumph")]}
    sp.write_span_memories(conn, pid, span2, now)
    new = [x for x in _mems(conn, nett) if x not in before]
    check("2.1 the net outcome: glad of it, for a month",
          len(new) == 1 and new[0].startswith(f"{lord_name} sought my company for a month between ")
          and new[0].endswith("and I was glad of it."), str(new))

    # ---- 3. one per soul per span, and a mixed week reads as such
    before = _mems(conn, other)
    span3 = {"id": "sp_mem_probe3", "days": 7, "start_day": day - 7, "lord_id": pid, "fort_id": fort,
             "beat_log": [beat("flirt", other, "mixed"), beat("befriend", other, "success")]}
    sp.write_span_memories(conn, pid, span3, now)
    sp.write_span_memories(conn, pid, span3, now)      # twice: the span remembers who it wrote
    new = [x for x in _mems(conn, other) if x not in before]
    check("3.1 one memory per soul per span, even written twice", len(new) == 1, str(new))
    check("3.2 a mixed week: let it pass", bool(new) and new[0].endswith("I let it pass."), str(new))

    return _end()


def _end():
    try:
        import main as m
        m.conn.close()
        m.db.close()
    except Exception:
        pass
    print(f"\n{len(PASSED)} passed, {len(FAILED)} failed")
    if FAILED:
        print("FAILED:")
        for f in FAILED:
            print(f"  {f}")
        sys.exit(1)


if __name__ == "__main__":
    main_()
