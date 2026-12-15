"""
day1_account_consolidation_probe.py - regression probe for bug #10:
  A  1066-01-01 (START_DATE) daily_pass / strike_opening skips _run_month:
     0 month LedgerNodes, 0 steward account letters, player treasuries unchanged.
  B  1066-02-01 multi-title player with 1 Steward gets >= 2 per-title LedgerNodes
     and EXACTLY 1 consolidated steward account letter (zero-amount headers/subtotals,
     exact combined net, zero double-counting in account_cover._facts).
  C  Different Stewards across titles produce 1 consolidated letter per Steward.
  D  Single-title player gets 1 letter with no redundant section headers/subtotals.
"""
import datetime
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

if not os.environ.get("SOVEREIGN_WORLD_DIR"):
    print("REFUSING to run: SOVEREIGN_WORLD_DIR unset - use run_probes.py.")
    sys.exit(2)
os.environ.setdefault("SOVEREIGN_NO_LLM", "1")
os.environ.setdefault("SOVEREIGN_ACCOST_P", "0")
os.environ.setdefault("SOVEREIGN_INTRO_DONE", "1")

import main as m  # noqa: E402
from db import account_cover, finance_engine as fe, lord_day, post_engine as pe, probe_harness  # noqa: E402

PASSED, FAILED = [], []


def check(name, cond, detail=""):
    (PASSED if cond else FAILED).append(name)
    print(("PASS " if cond else "FAIL ") + name
          + (f" - {detail}" if detail and not cond else ""), flush=True)


def rows(conn, q, p=None):
    res = conn.execute(q, p or {})
    out = []
    while res.has_next():
        out.append(res.get_next())
    return out


def main_():
    probe_harness.assert_single_identity()
    conn = m.conn
    pid = rows(conn, "MATCH (c:Character) WHERE 'Player' IN c.roles "
                     "RETURN c.id ORDER BY c.id LIMIT 1")[0][0]
    account_cover.queue = lambda *a, **k: True

    def clear_accounts():
        for l in pe.all_letters(conn):
            if l.get("origin") == "instrument" and l.get("intent") == "news" \
                    and (l.get("form") or {}).get("kind") == "account":
                pe._detach_item(conn, l["id"])
                conn.execute("MATCH (i:ItemNode {id: $i}) DELETE i", {"i": l["id"]})
        conn.execute("MATCH (l:LedgerNode {kind: 'month'}) DELETE l")

    def acct_letters(since_min=0):
        return [l for l in pe.all_letters(conn)
                if l.get("recipient_cid") == pid and l.get("origin") == "instrument"
                and l.get("intent") == "news"
                and (l.get("form") or {}).get("kind") == "account"
                and int(l.get("sent_minute") or 0) >= since_min]

    def set_cur(day_ord):
        st = fe._load_state(conn)
        st["day"] = day_ord
        fe._save_state(conn, st)

    def _gold():
        return {r[0]: int(r[1] or 0) for r in rows(
            conn, "MATCH (p:Character {id: $p})-[:HOLDS_TITLE]->(t:TitleNode) RETURN t.id, t.gold ORDER BY t.id", {"p": pid})}

    jan1, feb1, mar1, apr1 = [datetime.date(1066, m_, 1).toordinal() for m_ in (1, 2, 3, 4)]

    # ---- A: Day-1 (1066-01-01) skips _run_month
    clear_accounts()
    set_cur(0)
    gold0 = _gold()
    conn.execute("MATCH (g:GameState) SET g.current_date = date('1066-01-01'), g.current_time = 840")
    lord_day.strike_opening(conn, [], now_min=jan1 * 1440 + 840, day_ord=jan1, reason="probe")
    gold1 = _gold()
    led_jan1 = rows(conn, "MATCH (l:LedgerNode {kind: 'month', day: $d}) RETURN l.id", {"d": jan1})
    check("A.1 1066-01-01 advances cursor without running monthly account",
          int(fe._load_state(conn).get("day") or 0) == jan1 and not led_jan1, str(led_jan1))
    check("A.2 1066-01-01 mints 0 steward account letters", not acct_letters(), str(acct_letters()))
    check("A.3 1066-01-01 leaves all player title treasuries unchanged", gold1 == gold0, f"{gold0} -> {gold1}")

    # Ensure player holds >= 2 titles (one County + higher or second County) and a Steward
    held = rows(conn, "MATCH (p:Character {id: $p})-[:HOLDS_TITLE]->(t:TitleNode) "
                      "RETURN t.id, t.tier, t.name ORDER BY t.id", {"p": pid})
    if len(held) < 2:
        extra = rows(conn, "MATCH (c:Character)-[:HOLDS_TITLE]->(t:TitleNode) "
                           "WHERE c.id <> $p AND t.tier = 'Count' RETURN c.id, t.id ORDER BY t.id LIMIT 1",
                     {"p": pid})
        if extra:
            conn.execute("MATCH (c:Character {id: $c})-[r:HOLDS_TITLE]->(t:TitleNode {id: $t}) DELETE r",
                         {"c": extra[0][0], "t": extra[0][1]})
            conn.execute("MATCH (p:Character {id: $p}), (t:TitleNode {id: $t}) CREATE (p)-[:HOLDS_TITLE]->(t)",
                         {"p": pid, "t": extra[0][1]})
            held = rows(conn, "MATCH (p:Character {id: $p})-[:HOLDS_TITLE]->(t:TitleNode) "
                              "RETURN t.id, t.tier, t.name ORDER BY t.id", {"p": pid})
    stew_cands = [r[0] for r in rows(
        conn, "MATCH (c:Character) WHERE c.id <> $p AND coalesce(c.is_dead, false) = false "
              "RETURN c.id ORDER BY c.id LIMIT 3", {"p": pid})]
    real_stew = next((r[0] for r in rows(
        conn, "MATCH (c:Character) WHERE c.council_of = $p RETURN c.id, c.roles ORDER BY c.id", {"p": pid})
        if "steward" in {str(x).strip().lower() for x in (r[1] or [])}), None)
    check("B.0 player holds >= 2 titles and steward candidates exist", len(held) >= 2 and len(stew_cands) >= 2)
    if len(held) < 2 or len(stew_cands) < 2:
        m.conn.close(); m.db.close()
        sys.exit(1)

    st = fe._load_state(conn)
    st.setdefault("steward", {})
    for tid, _tier, _nm in held:
        st["steward"][tid] = {"cid": real_stew or stew_cands[0], "stw": 10}
    fe._save_state(conn, st)

    # ---- B: 1066-02-01 consolidated letter across all player titles with 1 Steward
    clear_accounts()
    conn.execute("MATCH (g:GameState) SET g.current_date = date('1066-02-01'), g.current_time = 600")
    set_cur(feb1 - 1)
    fe.daily_pass(conn, feb1, [])
    leds = rows(conn, "MATCH (l:LedgerNode {kind: 'month', day: $d}) RETURN l.title_id, l.net ORDER BY l.title_id",
                {"d": feb1})
    p_tids = {r[0] for r in held}
    p_leds = [r for r in leds if r[0] in p_tids]
    feb_lets = acct_letters(feb1 * 1440)
    check("B.1 per-title LedgerNodes exist for every player title", len(p_leds) == len(p_tids), str(p_leds))
    check("B.2 exactly 1 consolidated steward account letter minted", len(feb_lets) == 1, str(len(feb_lets)))
    if feb_lets:
        form = feb_lets[0].get("form") or {}
        flines = form.get("lines") or []
        note_headers = [x for x in flines if x.get("dir") == "" and str(x.get("label") or "").startswith("— ")]
        subtotals = [x for x in flines if x.get("dir") == "" and str(x.get("label") or "").startswith("Subtotal (")]
        _frows, fnet = account_cover._facts(form)
        total_net = sum(int(r[1] or 0) for r in p_leds)
        check("B.3 consolidated form has per-title headers and zero-dir subtotals",
              len(note_headers) == len(p_tids) and len(subtotals) == len(p_tids), str((note_headers, subtotals)))
        check("B.4 form net equals sum of per-title LedgerNode.net (no double-counting)",
              fnet == total_net, f"facts={fnet} vs ledgers={total_net}")

    # ---- C: Different stewards -> 1 letter per distinct Steward
    st = fe._load_state(conn)
    st.setdefault("steward", {})[held[0][0]] = {"cid": stew_cands[0], "stw": 10}
    for tid, _tier, _nm in held[1:]:
        st["steward"][tid] = {"cid": stew_cands[1], "stw": 10}
    fe._save_state(conn, st)
    conn.execute("MATCH (g:GameState) SET g.current_date = date('1066-03-01'), g.current_time = 600")
    set_cur(mar1 - 1)
    _real_snap = fe._steward_snapshot
    fe._steward_snapshot = lambda c, s, t, seat, **kw: (
        s["steward"][t["id"]] if t["id"] in p_tids else _real_snap(c, s, t, seat, **kw))
    try:
        fe.daily_pass(conn, mar1, [])
    finally:
        fe._steward_snapshot = _real_snap
    mar_lets = acct_letters(mar1 * 1440)
    check("C.1 two distinct stewards produce 2 separate consolidated letters",
          len(mar_lets) == 2 and {l["sender_cid"] for l in mar_lets} == {stew_cands[0], stew_cands[1]},
          str([(l.get("sender_cid"), l.get("id")) for l in mar_lets]))

    # ---- D: Single-title player keeps plain form without section headers
    for tid, _tier, _nm in held[1:]:
        conn.execute("MATCH (p:Character {id: $p})-[r:HOLDS_TITLE]->(t:TitleNode {id: $t}) DELETE r",
                     {"p": pid, "t": tid})
    conn.execute("MATCH (g:GameState) SET g.current_date = date('1066-04-01'), g.current_time = 600")
    set_cur(apr1 - 1)
    fe.daily_pass(conn, apr1, [])
    apr_lets = acct_letters(apr1 * 1440)
    apr_lines = ((apr_lets[0].get("form") or {}).get("lines") or []) if apr_lets else []
    check("D.1 single-title player gets 1 letter with no section header/subtotal rows",
          len(apr_lets) == 1 and not any(str(x.get("label") or "").startswith("— ") for x in apr_lines),
          str(apr_lines))

    m.conn.close()
    m.db.close()
    print(f"\n{len(PASSED)} passed, {len(FAILED)} failed")
    if FAILED:
        print("FAILED:", FAILED)
        sys.exit(1)


if __name__ == "__main__":
    main_()
