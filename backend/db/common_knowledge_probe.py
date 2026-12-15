"""Offline probe for Living Towns WP-P5: COMMON KNOWLEDGE of a place for a soul just
written (`db/common_knowledge.py: grant_place_knowledge`) and the chip "What is being
said?" (`ask_news`: main._deed_chips, deed_menu.build_deed_menu / menu_prompt_lines).

Checks:
  A. a thin soul of the town learns exactly the PUBLIC, FRESH, non-hushed deed held by
     >= 2 written souls of her place ('told', source = a holder) - not the one held by
     one, not the secret one, not the stale one; the return value is the count.
  B. a second call returns 0 and adds nothing.
  C. a deed she is party to (actor) is never given.
  D. a thin soul of ANOTHER place gains none of the town's deeds.
  E. the cap (6): 8 qualifying deeds -> 6, the more widely held first.
  F. a child under MIN_TALKING_AGE and a dead soul: 0.
  G. ask_news, menu side: news line + deed line / the NONE line / ASKED wins / absent.
  H. the chip handler: flag set, narration, a second asking chip ignored.

Run:
    backend/.venv/Scripts/python.exe backend/db/run_probes.py --probe common_knowledge_probe
"""
import datetime
import os
import sys
import types

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
if not os.environ.get("SOVEREIGN_WORLD_DIR"):
    print("REFUSING to run: SOVEREIGN_WORLD_DIR unset - use the runner "
          "(the live world must never be opened by a probe).")
    sys.exit(2)
os.environ.setdefault("SOVEREIGN_NO_LLM", "1")

import main  # noqa: E402  - boots the world copy exactly as uvicorn would
from db import (  # noqa: E402
    acquaintance,
    common_knowledge as ck,
    deed_menu,
    deeds,
    drama_engine,
    name_knowledge,
    noble_travel,
    word,
    word_spread as ws,
)
import dialogue_dynamic_ext as ddx  # noqa: E402
import move_engine  # noqa: E402

conn = main.conn
deeds.ensure_schema(conn)
name_knowledge.ensure_schema(conn)

fails = []
TOTAL = 0


def check(label, ok, detail=""):
    global TOTAL
    TOTAL += 1
    print(f"  [{'PASS' if ok else 'FAIL'}] {label}" + (f" ({detail})" if detail else ""))
    if not ok:
        fails.append(label)


def _edges(cid):
    """{deed id: (via, source)} of every KNOWS_DEED edge of `cid`."""
    return {r[0]: (r[1] or "", r[2] or "") for r in word._rows(
        conn, "MATCH (:Character {id: $c})-[r:KNOWS_DEED]->(d:Deed) "
              "RETURN d.id, r.via, coalesce(r.source, '')", {"c": cid})}


def _clear(cid):
    conn.execute("MATCH (c:Character {id: $c})-[r:KNOWS_DEED]->(:Deed) DELETE r",
                 {"c": cid})


def _mk(kind, actor, did, minute, sev=4):
    d = deeds.record(conn, kind, actor, fort_id=fort_id, county_id=county_id,
                     minute=minute, deed_id=did, teach_doers=False)
    conn.execute("MATCH (d:Deed {id: $d}) SET d.severity = $s", {"d": did, "s": sev})
    return d


def _hold(deed, *holders):
    for h in holders:
        deeds.learn(conn, h, deed, "saw", now - 5, feel=False, queue=False)


now = drama_engine.now_abs(conn)
today = word._one(conn, "MATCH (g:GameState) RETURN g.current_date")[0]
news_days = ws._news_days()

pid = word._one(conn, "MATCH (c:Character) WHERE 'Player' IN c.roles RETURN c.id "
                      "ORDER BY c.id LIMIT 1")[0]
fort_id = noble_travel._fort_of(pid)
keep_rows = word._rows(
    conn, "MATCH (f:LocationNode {id: $f})-[:CONTAINS]->(s:LocationNode) "
          "WHERE s.type = 'Structure' RETURN s.id, s.name ORDER BY s.id", {"f": fort_id})
keep_id = next((k[0] for k in keep_rows if "Keep" in (k[1] or "")),
               keep_rows[0][0] if keep_rows else None)
main.travel_to_room(main.TravelRequest(room_id=keep_id))
room_id = main.character_locations.get(pid)
assert room_id, "the player stands nowhere"
crow = word._one(
    conn, "MATCH (co:LocationNode {type: 'County'})-[:CONTAINS*1..3]->"
          "(f:LocationNode {id: $f}) RETURN co.id ORDER BY co.id LIMIT 1", {"f": fort_id})
county_id = crow[0] if crow else ""

place, place_souls = ws._souls_at(conn, room_id, int(now) // 1440, ws._on_the_road())
assert place, "the seat room is in no place"
# A clean slate: nobody of this place holds anything but what the probe gives.
for s in place_souls:
    _clear(s)

# Spares: grown, written, living, not the player, not already in this place.
_rows = word._rows(
    conn, "MATCH (c:Character) WHERE coalesce(c.is_placeholder, false) = false "
          "AND coalesce(c.is_dead, false) = false AND NOT 'Player' IN c.roles "
          "AND c.dob IS NOT NULL RETURN c.id, c.dob ORDER BY c.id")
pool = [r[0] for r in _rows
        if (today - r[1]).days >= 20 * 365 and r[0] not in place_souls]
assert len(pool) >= 18, f"need >= 18 spare grown souls, got {len(pool)}"
(W1, W2, W3, ACT, T_A, T_C, T_E, T_F, T_DEAD, O1, O2, T_O, S, S2, D) = pool[:15]
T_E_MORE = pool[15:18]      # three more patrons: not a chorus (E.4)
for c in (W1, W2, W3):
    move_engine._write_both(c, room_id)


def _thin(c, where, dob=None, dead=False):
    """Make a spare soul a thin one of `where`: placeholder, no knowledge."""
    _clear(c)
    conn.execute("MATCH (c:Character {id: $c}) SET c.is_placeholder = true", {"c": c})
    if dob is not None:
        conn.execute("MATCH (c:Character {id: $c}) SET c.dob = $d", {"c": c, "d": dob})
    if dead:
        conn.execute("MATCH (c:Character {id: $c}) SET c.is_dead = true", {"c": c})
    move_engine._write_both(c, where)


def _souls_now():
    return ws._souls_at(conn, room_id, int(now) // 1440, ws._on_the_road())[1]


check("setup: W1..W3 are talking souls of the seat place",
      all(w in _souls_now() for w in (W1, W2, W3)), f"place={place}")

# ---------------------------------------------------------------------------
print("\n=== A. exactly the common, public, fresh deed ===")
pub2 = _mk("open_granary", ACT, "ck_pub2", now - 1440)         # public, fresh, two hold
pub1 = _mk("open_granary", ACT, "ck_pub1", now - 1440)         # public, fresh, ONE holds
sec2 = _mk("plot_begun", ACT, "ck_sec2", now - 1440)           # secret, two hold
old2 = _mk("open_granary", ACT, "ck_old2", now - 4 * news_days * 1440)  # stale, two hold
_hold(pub2, W1, W2)
_hold(pub1, W3)
_hold(sec2, W1, W2)
_hold(old2, W1, W2)
check("setup: the four deeds' publicity/freshness are what the probe means",
      ws._publicity({"kind": "open_granary"}) == "public"
      and ws._publicity({"kind": "plot_begun"}) == "secret"
      and ws._fresh_mult({"minute": now - 4 * news_days * 1440, "severity": 4}, now) <= 0
      and ws._fresh_mult({"minute": now - 1440, "severity": 4}, now) > 0)

_thin(T_A, room_id)
n_a = ck.grant_place_knowledge(conn, T_A)
e_a = _edges(T_A)
check("A.1 she learns exactly the common public fresh deed",
      set(e_a) == {pub2}, f"got {sorted(e_a)}")
check("A.2 learned 'told', source one of its two holders",
      e_a.get(pub2, ("", ""))[0] == "told" and e_a.get(pub2, ("", ""))[1] in (W1, W2),
      str(e_a.get(pub2)))
check("A.3 return value == number learned (1)", n_a == 1, f"n={n_a}")
check("A.4 not the one-holder / secret / stale deeds",
      not ({pub1, sec2, old2} & set(e_a)))

# ---------------------------------------------------------------------------
print("\n=== B. idempotent ===")
n_b = ck.grant_place_knowledge(conn, T_A)
check("B.1 a second call returns 0 and adds nothing",
      n_b == 0 and set(_edges(T_A)) == {pub2}, f"n={n_b} {sorted(_edges(T_A))}")

# ---------------------------------------------------------------------------
print("\n=== C. a deed she is party to ===")
_thin(T_C, room_id)
own = _mk("open_granary", T_C, "ck_own", now - 1440)
conn.execute("MATCH (c:Character {id: $c})-[r:KNOWS_DEED]->(d:Deed {id: 'ck_own'}) DELETE r",
             {"c": T_C})
_hold(own, W1, W2)
check("C.setup: she is INVOLVED_IN the deed",
      any(c == T_C for c, _r in deeds.cast_bulk(conn, [own]).get(own, ())))
n_c = ck.grant_place_knowledge(conn, T_C)
e_c = _edges(T_C)
check("C.1 the deed she is party to is not given; the others she may hear are",
      own not in e_c and set(e_c) == {pub2}, f"got {sorted(e_c)} n={n_c}")

# ---------------------------------------------------------------------------
print("\n=== D. a thin soul of another place ===")
other = word._rows(
    conn, "MATCH (l:LocationNode) WHERE l.type IN ['Settlement', 'Village', 'Fortification'] "
          "AND l.id <> $p RETURN l.id ORDER BY l.id", {"p": place})
other_place = next((o[0] for o in other
                    if ws._souls_at(conn, o[0], int(now) // 1440, ())[0] == o[0]), None)
check("D.setup: another place exists", bool(other_place))
for s in ws._souls_at(conn, other_place, int(now) // 1440, ())[1]:
    _clear(s)
for c in (O1, O2):
    move_engine._write_both(c, other_place)
_thin(T_O, other_place)
n_d = ck.grant_place_knowledge(conn, T_O)
check("D.1 gains none of the town's deeds",
      n_d == 0 and not ({pub2, pub1, sec2, old2, own} & set(_edges(T_O))),
      f"n={n_d} {sorted(_edges(T_O))}")
# And the other place's own common knowledge is its own.
od = _mk("open_granary", ACT, "ck_other", now - 1440)
_hold(od, O1, O2)
n_d2 = ck.grant_place_knowledge(conn, T_O)
check("D.2 she learns her own place's common deed and only that",
      set(_edges(T_O)) == {od} and n_d2 == 1, f"{sorted(_edges(T_O))}")
for c in (O1, O2):
    _clear(c)

# ---------------------------------------------------------------------------
print("\n=== E. the cap ===")
for w in (W1, W2, W3):
    _clear(w)
e_ids = [f"ck_e{i}" for i in range(1, 9)]
for i, did in enumerate(e_ids, 1):
    _mk("open_granary", ACT, did, now - 1440)
    _hold(did, W1, W2, *((W3,) if i >= 7 else ()))
_thin(T_E, room_id)
n_e = ck.grant_place_knowledge(conn, T_E)
e_e = _edges(T_E)
check("E.1 cap: eight qualify, six are learned",
      n_e == ck.COMMON_KNOWLEDGE_MAX == 6 and len(e_e) == 6, f"n={n_e} {sorted(e_e)}")
check("E.2 the more widely held (three holders) come first",
      "ck_e7" in e_e and "ck_e8" in e_e)
# 11-11: every soul knows the place's COMMON_SHARED most-told deeds; the rest
# of her share is her own stable draw, so patrons are not a chorus.
check("E.3 the most-told few are in (both three-holder deeds, then the first two-holder)",
      {"ck_e7", "ck_e8", "ck_e1"} <= set(e_e), f"learned {sorted(e_e)}")
shares = [frozenset(e_e)]
for t in T_E_MORE:
    _thin(t, room_id)
    ck.grant_place_knowledge(conn, t)
    shares.append(frozenset(_edges(t)))
check("E.4 four patrons of one town do not all know the same six",
      len(set(shares)) > 1 and all(len(x) == 6 for x in shares),
      f"{[sorted(x) for x in shares]}")
check("E.5 each share holds the most-told few",
      all({"ck_e7", "ck_e8", "ck_e1"} <= x for x in shares))
check("E.6 a second grant for the same soul adds nothing (stable draw)",
      ck.grant_place_knowledge(conn, T_E) == 0 and frozenset(_edges(T_E)) == shares[0])

# ---------------------------------------------------------------------------
print("\n=== F. a child, and the dead ===")
child_dob = today - datetime.timedelta(days=365 * (ws.MIN_TALKING_AGE - 2))
_thin(T_F, room_id, dob=child_dob)
n_f = ck.grant_place_knowledge(conn, T_F)
check("F.1 a child under MIN_TALKING_AGE learns nothing",
      n_f == 0 and not _edges(T_F), f"n={n_f}")
_thin(T_DEAD, room_id, dead=True)
n_g = ck.grant_place_knowledge(conn, T_DEAD)
check("F.2 a dead soul learns nothing", n_g == 0 and not _edges(T_DEAD), f"n={n_g}")

# ---------------------------------------------------------------------------
print("\n=== G. ask_news, menu side ===")
for c in (S, S2):
    move_engine._write_both(c, room_id)
    _clear(c)
    acquaintance.ensure_has_met(conn, c, pid)
    for tbl, sc in (("OPINION_OF", 50), ("TRUST_OF", 50), ("FEAR_OF", 0)):
        conn.execute(f"MATCH (:Character {{id: $a}})-[r:{tbl}]->(:Character {{id: $b}}) "
                     f"DELETE r", {"a": c, "b": pid})
        conn.execute(f"MATCH (a:Character {{id: $a}}), (b:Character {{id: $b}}) "
                     f"CREATE (a)-[:{tbl} {{score: $s}}]->(b)", {"a": c, "b": pid, "s": sc})
    name_knowledge.ensure_knows_name(conn, c, D, "met", now - 100)
    name_knowledge.ensure_knows_name(conn, c, ACT, "met", now - 100)
news = _mk("open_granary", D, "ck_news", now - 1440)
_hold(news, S)
player, npcs = main.fetch_characters(conn, scene_ids=[pid, S, S2])
by_id = {n["id"]: n for n in npcs}
locs = {c["id"]: room_id for c in [player] + npcs}
allc = [player] + npcs


def _lines(speaker, **kw):
    sess = types.SimpleNamespace(members={pid, speaker["id"]}, **kw)
    menu = deed_menu.build_deed_menu(conn, speaker, allc, sess, locations=locs,
                                     now_min=now, room_id=room_id)
    return menu, deed_menu.menu_prompt_lines(menu).get("tellable", "")


m1, t1 = _lines(by_id[S], ask_news=True)
check("G.1 ask_news + a tellable deed: the news line above the deed line",
      news in [x["id"] for x in m1["tellable_deeds"]]
      and ddx.DYN_MENU_TELL_NEWS in t1 and "- t1: " in t1
      and t1.index(ddx.DYN_MENU_TELL_NEWS) < t1.index("- t1: "), repr(t1))
m2, t2 = _lines(by_id[S2], ask_news=True)
check("G.2 ask_news + nothing to tell: exactly the NONE line",
      t2 == ddx.DYN_MENU_TELL_NEWS_NONE + "\n", repr(t2))
m3, t3 = _lines(by_id[S], ask_news=True, ask_about=D)
check("G.3 ask_about wins: the ASKED line, never the news line",
      ddx.fill(ddx.DYN_MENU_TELL_ASKED, name=m3.get("ask_about_name")) in t3
      and ddx.DYN_MENU_TELL_NEWS not in t3 and not m3.get("ask_news"), repr(t3))
m4, t4 = _lines(by_id[S])
check("G.4 neither: no news line (and no NONE line for the empty speaker)",
      ddx.DYN_MENU_TELL_NEWS not in t4 and "hereabouts" not in t4
      and "hereabouts" not in _lines(by_id[S2])[1], repr(t4))

# ---------------------------------------------------------------------------
print("\n=== H. the chip handler ===")
main.parley_ask_news = False
_a, _c, v = main._deed_chips(conn, player, [by_id[S]], [{"verb": "ask_news"}], "", now)
check("H.1 the chip sets parley_ask_news and narrates",
      getattr(main, "parley_ask_news", False) is True and len(v) == 1
      and v[0]["verb"] == "ask_news" and v[0]["outcome"] == "done"
      and v[0]["line"] == "*You ask what is being said hereabouts.*", str(v))
main.parley_ask_news = False
_a, _c, v2 = main._deed_chips(
    conn, player, [by_id[S]], [{"verb": "ask_about", "who": D}, {"verb": "ask_news"}],
    "", now)
check("H.2 one asking chip per line: ask_about first, ask_news ignored",
      getattr(main, "parley_ask_news", False) is not True
      and [x["verb"] for x in v2] == ["ask_about"], str(v2))
main.parley_ask_news = False
main.parley_ask_about = None

# B2 (FIXES-1): a chip-only ask is the lord's own non-empty line, not a blank in the record.
_out_n, _out_a = {}, {}
main._deed_chips(conn, player, [by_id[S]], [{"verb": "ask_news"}], "", now, out=_out_n)
main._deed_chips(conn, player, [by_id[S]], [{"verb": "ask_about", "who": D}], "", now, out=_out_a)
check("H.3 each asking chip hands post_chat_turn its stage line for an empty box",
      _out_n.get("ask_line") == "*You ask what is being said hereabouts.*"
      and str(_out_a.get("ask_line") or "").startswith("*You ask what they know of "),
      f"{_out_n} {_out_a}")
import inspect as _insp
import re as _re
_pct = _insp.getsource(main.post_chat_turn)
check("H.4 post_chat_turn files that line as the player's when the box was empty, keeps the asking "
      "off the body-token lane, and clears it when the turn lulls",
      '_chip_out.get("ask_line")' in _pct
      # 431dc12f (Living Towns: the town's rites) appended "stand_godfather" to this
      # exclusion tuple, so the old literal '"ask_about", "ask_news")]' no longer
      # matches; check that both asking verbs are still excluded from _exec_tokens.
      and bool(_re.search(r'_exec_tokens = \[[^\]]*?not in \(([^)]*)\)\]', _pct, _re.S))
      and all(f'"{v}"' in _re.search(
          r'_exec_tokens = \[[^\]]*?not in \(([^)]*)\)\]', _pct, _re.S).group(1)
          for v in ("ask_about", "ask_news"))
      and _pct.count('globals()["parley_ask_news"] = False') >= 1)
main.parley_ask_news = False
main.parley_ask_about = None

print(f"\n{TOTAL - len(fails)}/{TOTAL} checks passed")
if fails:
    print("FAILED:", "; ".join(fails))
    sys.exit(1)
print("common_knowledge_probe: OK")
