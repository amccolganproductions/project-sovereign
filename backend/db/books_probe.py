"""A copied book can be read (Q3, 11-14): db/books.py, `GET /api/books`, `POST /api/books/read`, and the
Span "study" pursuit reading an unread book through the same latch.

Checks: every title has a subject (one of the five skills) and 2..7 sittings; a sitting moves the clock
and costs no coin; the last sitting gives ONE step in the mapped skill, told as a feeling band (no
number); a second copy, a sold-and-rebought copy and a re-read teach nothing; another reader can read a
copy given to him; a book left half-read keeps its progress; no sitting on the road; the study pursuit
reads an unread book in place of the generic lesson (one book per span, same latch, no double lesson)
and a lord with no unread book gets the generic lesson unchanged; the HTTP routes answer.

Headless (NO_LLM), on a world COPY:
    backend\\.venv\\Scripts\\python.exe backend\\db\\run_probes.py --probe books_probe
"""
import datetime
import json
import os
import re
import shutil
import sys
import tempfile
import uuid

_HERE = os.path.dirname(os.path.abspath(__file__))
_BACKEND = os.path.dirname(_HERE)
if _BACKEND not in sys.path:
    sys.path.insert(0, _BACKEND)

if not os.environ.get("SOVEREIGN_WORLD_DIR") \
        and not os.environ.get("SOVEREIGN_PROBE_SRC_DB"):
    print("REFUSING to run: SOVEREIGN_WORLD_DIR unset — use run_probes.py "
          "(the live world must never be opened by a probe).")
    sys.exit(2)
os.environ.setdefault("SOVEREIGN_NO_LLM", "1")

from db import probe_harness as ph  # noqa: E402

PASSED, FAILED = [], []


def check(name, cond, detail=""):
    (PASSED if cond else FAILED).append(name)
    print(("PASS " if cond else "FAIL ") + name
          + (f" — {detail}" if detail and not cond else ""))


def main():
    work = tempfile.mkdtemp(prefix="books_probe_",
                            dir=os.environ.get("SOVEREIGN_PROBE_WORK_DIR") or None)
    db = conn = None
    try:
        src = ph.resolve_src_db()
        if not os.path.exists(src):
            check("source world exists", False, f"no world at {src}")
        else:
            db, conn = ph.open_world(ph.fresh_world(work, src, "books_probe"))
            ph.assert_single_identity()
            skip_reason = run(conn)
            if skip_reason:
                print(f"SKIP: {skip_reason}")
                return 0
    except Exception as e:
        import traceback
        traceback.print_exc()
        check("probe ran without crashing", False, str(e))
    finally:
        if db is not None:
            ph.close_world(db, conn)
        shutil.rmtree(work, ignore_errors=True)

    print(f"\n{len(PASSED)} passed, {len(FAILED)} failed")
    if FAILED:
        print("FAILED:")
        for f in FAILED:
            print(f"  {f}")
    return 1 if FAILED else 0


def run(conn):
    import trade_api
    import world_clock
    from db import books, commissions as cm, skills, span_engine, span_pursuits, span_tables
    from db.placeholder_generator import insert_placeholder_char

    rows = lambda q, p=None: ph.rows(conn, q, p)  # noqa: E731

    def one(q, p=None):
        r = rows(q, p)
        return r[0] if r else None

    # ---- A. The table ---------------------------------------------------------------------------
    check("A1 every title in BOOK_KINDS has a subject mapped to one of the five skills, and 2..7 sittings",
          set(books.SUBJECTS) == set(cm.BOOK_KINDS)
          and all(books.SUBJECTS[k][0] in skills.SKILLS for k in cm.BOOK_KINDS)
          and all(2 <= books.sittings_for(k) <= 7 for k in cm.BOOK_KINDS),
          str({k: (books.SUBJECTS.get(k), books.sittings_for(k)) for k in cm.BOOK_KINDS}))
    check("A2 the dearer (longer) books never take fewer sittings",
          all(books.sittings_for(a) <= books.sittings_for(b)
              for a in cm.BOOK_KINDS for b in cm.BOOK_KINDS
              if cm.BOOK_KINDS[a]["price"] <= cm.BOOK_KINDS[b]["price"]))

    prow = one("MATCH (c:Character) WHERE 'Player' IN c.roles RETURN c.id ORDER BY c.id LIMIT 1")
    if not prow:
        PASSED.clear()
        return "world has no Player character"
    pid = prow[0]
    locations = ph.wire(conn)
    skills.ensure_schema(conn)
    trade_api.configure(conn)
    conn.execute("MATCH (g:GameState) SET g.current_date = $d, g.current_time = $t",
                 {"d": datetime.date(1066, 3, 7), "t": 600})
    conn.execute("MATCH (c:Character {id: $p}) SET c.gold = 5000", {"p": pid})
    # a lone soul to give a book to
    reader = "probe_reader_b"
    insert_placeholder_char(conn, reader, "Edric Reader", datetime.date(1030, 5, 1), "Male",
                            is_noble=False, roles=["Resident"], dynasty="")

    def gold(c):
        return int(one("MATCH (c:Character {id: $c}) RETURN coalesce(c.gold, 0)", {"c": c})[0])

    def give_copy(owner, key, extra=None):
        iid = f"item_{uuid.uuid4().hex[:12]}"
        blob = {"kind": "book", "book_key": key, "prov": {"commissioned": "probe", "day": 1}}
        blob.update(extra or {})
        conn.execute("CREATE (i:ItemNode {id: $id, name: $n, value: $v, bonus: '', blob: $b})",
                     {"id": iid, "n": cm.BOOK_KINDS[key]["noun"], "v": cm.book_price(key),
                      "b": json.dumps(blob)})
        conn.execute("MATCH (c:Character {id: $p}), (i:ItemNode {id: $i}) "
                     "CREATE (c)-[:OWNS_ITEM]->(i)", {"p": owner, "i": iid})
        return iid

    def drop_copy(iid):
        conn.execute("MATCH (c:Character)-[r:OWNS_ITEM]->(i:ItemNode {id: $i}) DELETE r", {"i": iid})
        conn.execute("MATCH (i:ItemNode {id: $i}) DELETE i", {"i": iid})

    def set_skill(c, name, v):
        if name in skills.SKILLS:
            conn.execute(f"MATCH (c:Character {{id: $c}}) SET c.{name} = $v", {"c": c, "v": v})

    def sk(c, name):
        return int(skills.skill_of(conn, c, name))

    for c in (pid, reader):
        for n in skills.SKILLS:
            set_skill(c, n, 5)

    # ---- B. Reading through, once ----------------------------------------------------------------
    key = "book_boethius"                       # diplomacy
    total = books.sittings_for(key)
    skill = books.skill_of_book(key)
    item1 = give_copy(pid, key)
    lst = books.readable_books(conn, pid)
    check("B1 an owned copy is listed unread, with its skill, subject and sittings, readable",
          len(lst) == 1 and lst[0]["state"] == "unread" and lst[0]["can_read"] and lst[0]["done"] == 0
          and lst[0]["sittings"] == total and lst[0]["skill"] == skill, str(lst))
    gold0, t0, s0 = gold(pid), world_clock.tick_index(conn), sk(pid, skill)
    r1 = books.read_sitting(conn, pid, item1)
    t1 = world_clock.tick_index(conn)
    check("B2 a sitting moves the clock by its hours, costs no coin, records progress, no lesson yet",
          r1.get("ok") and r1["sitting"] == 1 and not r1["finished"] and r1["lesson"] is None
          and t1 - t0 == books.SITTING_MINUTES and gold(pid) == gold0 and sk(pid, skill) == s0,
          f"{r1} dt={t1 - t0}")
    check("B3 the half-read book keeps its progress (listed started, stamped on the item)",
          books.readable_books(conn, pid)[0]["state"] == "started"
          and books.readable_books(conn, pid)[0]["done"] == 1
          and json.loads(one("MATCH (i:ItemNode {id: $i}) RETURN i.blob", {"i": item1})[0])
          ["progress"][pid] == 1)
    last = None
    for _ in range(total - 1):
        last = books.read_sitting(conn, pid, item1)
    gained = sk(pid, skill) - s0
    check("B4 the last sitting gives exactly one step in the mapped skill",
          last and last.get("ok") and last["finished"] and last["lesson"] is not None and gained == 1,
          f"{last} gained={gained}")
    ans = json.dumps(last["lesson"]) + last["line"]
    check("B5 the answer is a FEELING BAND phrase, never a number",
          last["lesson"]["word"] == skills.skill_word(skill, sk(pid, skill))
          and not re.search(r"\d", last["lesson"]["line"]) and not re.search(r"\d", last["lesson"]["word"])
          and "skill" not in last["lesson"].get("line", "").lower(), ans)
    check("B6 the title is read for ever: marked in game state and on the item blob",
          key in books.books_read_of(conn, pid)
          and pid in json.loads(one("MATCH (i:ItemNode {id: $i}) RETURN i.blob", {"i": item1})[0])["read_by"]
          and one("MATCH (g:GameState) RETURN g.span_state")[0].find("books_read") >= 0)
    t_pre = world_clock.tick_index(conn)
    again = books.read_sitting(conn, pid, item1)
    check("B7 reading it again is refused, spends no time and teaches nothing",
          not again.get("ok") and world_clock.tick_index(conn) == t_pre and sk(pid, skill) == s0 + 1,
          str(again))
    t_after = t_pre
    # ---- C. A second copy; sold and bought again -------------------------------------------------
    item2 = give_copy(pid, key)
    lst2 = {b["item_id"]: b for b in books.readable_books(conn, pid)}
    r2 = books.read_sitting(conn, pid, item2)
    check("C1 a second copy of a read title shows read and teaches nothing",
          lst2[item2]["state"] == "read" and not r2.get("ok") and sk(pid, skill) == s0 + 1
          and world_clock.tick_index(conn) == t_after, str(r2))
    drop_copy(item1)
    drop_copy(item2)
    item3 = give_copy(pid, key)                 # sold the book, bought another
    r3 = books.read_sitting(conn, pid, item3)
    check("C2 selling the book and buying another copy teaches nothing more",
          not r3.get("ok") and sk(pid, skill) == s0 + 1 and books.readable_books(conn, pid)[0]["state"] == "read")
    # ---- D. Given to another soul ----------------------------------------------------------------
    rl = books.readable_books(conn, reader)
    check("D1 the lord's read title does not mark another reader (nothing owned: nothing listed)", rl == [])
    conn.execute("MATCH (c:Character {id: $p})-[r:OWNS_ITEM]->(i:ItemNode {id: $i}) DELETE r",
                 {"p": pid, "i": item3})
    conn.execute("MATCH (c:Character {id: $p}), (i:ItemNode {id: $i}) CREATE (c)-[:OWNS_ITEM]->(i)",
                 {"p": reader, "i": item3})
    rs0 = sk(reader, skill)
    got = None
    for _ in range(total):
        got = books.read_sitting(conn, reader, item3, advance=False)
    check("D2 a copy given away can be read by its new owner, who gets the lesson once",
          got and got.get("ok") and got["finished"] and sk(reader, skill) == rs0 + 1
          and not books.read_sitting(conn, reader, item3, advance=False).get("ok")
          and sk(pid, skill) == s0 + 1)
    # ---- E. Never finished; on the road ----------------------------------------------------------
    key_e = "book_chronicle"                    # intrigue
    item_e = give_copy(pid, key_e)
    books.read_sitting(conn, pid, item_e)
    e_state = [b for b in books.readable_books(conn, pid) if b["item_id"] == item_e][0]
    check("E1 a book started and never finished teaches nothing and keeps its place",
          e_state["state"] == "started" and e_state["done"] == 1 and sk(pid, "intrigue") == 5)
    real_travelling = books._travelling
    books._travelling = lambda c, cid: True
    on_road = books.read_sitting(conn, pid, item_e)
    listed = [b for b in books.readable_books(conn, pid) if b["item_id"] == item_e][0]
    books._travelling = real_travelling
    check("E2 no sitting on the road", not on_road.get("ok") and not listed["can_read"], str(on_road))
    # ---- F. The Span study pursuit ---------------------------------------------------------------
    key_f1, key_f2 = "book_laws", "book_bestiary"    # stewardship, martial
    drop_copy(item_e)
    f1, f2 = give_copy(pid, key_f1), give_copy(pid, key_f2)
    spec = span_tables.PURSUITS["study"]
    branch = spec["success"]
    span = {"id": "probe_span", "days": 7, "lord_id": pid, "skill_gains": {}}

    def study_beat(sp):
        return span_pursuits._apply_effects_table(
            conn, sp, pid, ["Player"], "study", "", pid, "", branch, spec, "success", int(sp["days"]),
            0, 0, 0, "probe|study", [])

    l0, st0, m0 = sk(pid, "learning"), sk(pid, "stewardship"), sk(pid, "martial")
    eff = study_beat(span)
    check("F1 the lord's study reads an unread book in place of the generic lesson "
          "(the mapped skill +1, learning unchanged)",
          eff.get("book", {}).get("finished") and eff["book"]["book_key"] in (key_f1, key_f2)
          and sk(pid, "learning") == l0
          and (sk(pid, "stewardship") - st0) + (sk(pid, "martial") - m0) == 1, str(eff))
    first_key = eff["book"]["book_key"]
    st1, m1 = sk(pid, "stewardship"), sk(pid, "martial")
    eff2 = study_beat(span)
    check("F2 a second study in the SAME span reads no second book and gives NO generic lesson "
          "(one lesson for the span, never both)",
          "book" not in eff2 and sk(pid, "learning") == l0
          and sk(pid, "stewardship") == st1 and sk(pid, "martial") == m1, str(eff2))

    # Once-per-span skill latch across book study and another pursuit ("train" -> martial), both orders,
    # and mid-span book arrival after generic study has already taught its lesson.
    train_spec = span_tables.PURSUITS["train"]
    train_branch = train_spec["success"]

    def beat_for(sp, actor_id, pur_id, p_spec, p_branch):
        return span_pursuits._apply_effects_table(
            conn, sp, actor_id, ["Player"], pur_id, "", actor_id, "", p_branch, p_spec,
            "success", int(sp["days"]), 0, 0, 0, f"probe|{pur_id}", [])

    for rc, rname in (("probe_reader_m1", "Oswin Reader"),
                      ("probe_reader_m2", "Aldhelm Reader"),
                      ("probe_reader_m3", "Wulfstan Reader")):
        insert_placeholder_char(conn, rc, rname, datetime.date(1032, 6, 1), "Male",
                                is_noble=False, roles=["Resident"], dynasty="")
        for n in skills.SKILLS:
            set_skill(rc, n, 5)

    give_copy("probe_reader_m1", "book_bestiary")
    span_st = {"id": "probe_span_st", "days": 7, "lord_id": "probe_reader_m1", "skill_gains": {}}
    eff_s1 = beat_for(span_st, "probe_reader_m1", "study", spec, branch)
    eff_t1 = beat_for(span_st, "probe_reader_m1", "train", train_spec, train_branch)
    check("F2b finishing a martial book in study latches span['skill_gains'] so train in the same span "
          "cannot grant a second martial step",
          eff_s1.get("book", {}).get("finished") is True
          and sk("probe_reader_m1", "martial") == 6
          and sk("probe_reader_m1", "learning") == 5
          and "martial" not in eff_t1, f"s1={eff_s1} t1={eff_t1}")

    give_copy("probe_reader_m2", "book_bestiary")
    span_ts = {"id": "probe_span_ts", "days": 7, "lord_id": "probe_reader_m2", "skill_gains": {}}
    eff_t2 = beat_for(span_ts, "probe_reader_m2", "train", train_spec, train_branch)
    eff_s2 = beat_for(span_ts, "probe_reader_m2", "study", spec, branch)
    check("F2c train before study in the same span prevents a second martial step and leaves the martial "
          "book unread rather than burning its latch for +0",
          sk("probe_reader_m2", "martial") == 6
          and "book" not in eff_s2
          and sk("probe_reader_m2", "learning") == 6
          and "book_bestiary" not in books.books_read_of(conn, "probe_reader_m2"),
          f"t2={eff_t2} s2={eff_s2}")

    span_mid = {"id": "probe_span_mid", "days": 7, "lord_id": "probe_reader_m3", "skill_gains": {}}
    eff_m1 = beat_for(span_mid, "probe_reader_m3", "study", spec, branch)
    give_copy("probe_reader_m3", "book_boethius")
    eff_m2 = beat_for(span_mid, "probe_reader_m3", "study", spec, branch)
    check("F2d once generic study gave its lesson on beat 1, a book arriving mid-span waits for the next "
          "span instead of granting a second lesson",
          "book" not in eff_m1 and "book" not in eff_m2
          and sk("probe_reader_m3", "learning") == 6
          and sk("probe_reader_m3", "diplomacy") == 5
          and "book_boethius" not in books.books_read_of(conn, "probe_reader_m3"),
          f"m1={eff_m1} m2={eff_m2}")
    span2 = {"id": "probe_span2", "days": 7, "lord_id": pid, "skill_gains": {}}
    eff3 = study_beat(span2)
    other = key_f1 if first_key == key_f2 else key_f2
    check("F3 the next span reads the OTHER unread book (two unread books, one per span)",
          eff3.get("book", {}).get("book_key") == other, str(eff3))
    span3 = {"id": "probe_span3", "days": 7, "lord_id": pid, "skill_gains": {}}
    l3 = sk(pid, "learning")
    eff4 = study_beat(span3)
    check("F4 a lord with no unread book gets the generic lesson exactly as before",
          "book" not in eff4 and sk(pid, "learning") == l3 + 1, str(eff4))
    check("F5 the Span-read titles are latched: sitting to them is refused, no lesson",
          not books.read_sitting(conn, pid, f1).get("ok") and not books.read_sitting(conn, pid, f2).get("ok"))
    # the staging survives a stale save of the span store and folds into the top level
    st_fresh = {"open_span": None, "history": []}
    books.absorb_span(st_fresh, span)
    check("F6 a closing span's staged reads fold into the top-level latch (absorb_span)",
          first_key in (st_fresh.get("books_read", {}).get(pid) or {}))
    short = {"id": "probe_short", "days": 1, "lord_id": pid, "skill_gains": {}}
    key_g = "book_gospels"                       # 7 sittings: a one-day span cannot finish it
    g_item = give_copy(pid, key_g)
    d0 = sk(pid, "diplomacy")
    l4 = sk(pid, "learning")
    eff5 = study_beat(short)
    check("F7 a span too short to finish a book leaves its progress and gives the generic lesson",
          eff5.get("book", {}).get("finished") is False and sk(pid, "learning") == l4 + 1
          and sk(pid, "diplomacy") == d0
          and [b for b in books.readable_books(conn, pid) if b["item_id"] == g_item][0]["done"] == 1,
          str(eff5))
    # ---- G. The routes ---------------------------------------------------------------------------
    locations[pid] = None
    got_list = trade_api.get_books()
    post = trade_api.post_books_read(trade_api.ReadBookBody(item_id=g_item))
    check("G1 GET /api/books lists readable books; POST /api/books/read takes a sitting",
          got_list.get("ok") and any(b["item_id"] == g_item for b in got_list["books"])
          and post.get("ok") and post["sitting"] == 2 and "clock" in post, f"{got_list} {post}")
    miss = trade_api.post_books_read(trade_api.ReadBookBody(item_id="nope"))
    check("G2 reading a book he does not have is refused plainly", not miss.get("ok") and miss.get("reason"))
    span_engine  # noqa: B018  (imported for the load path)
    return None


if __name__ == "__main__":
    sys.exit(main())
