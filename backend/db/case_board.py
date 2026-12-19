"""THE CASE BOARD, PRESS AND CONFRONT (cases epic C5d, plan ~/.claude/plans/cases-and-evidence.md 10i).

The board is the LORD'S VIEW ONLY: CaseNode.board (a small JSON string, never in `detail`, never on
anyone's knowledge): {"t": {key: "b"|"d"}, "l": [[a, b, "c"|"s"]], "m": {cid: "s"|"g"|"c"},
"p": [press keys]} - card tags (believe / disbelieve), the PLAYER'S links (contradicts / supports; no
server hints), suspect marks, and which presses he has already made (internal; never sent out).

    item_key_t(deed_id) / item_key_f(entry)      "t"/"f" + 8-hex crc32: the card keys /file hands out
    board_of(conn, case_id) -> {tags, links, marks}      what the client sees
    apply_op(conn, case_id, body, keys, cids)    -> the board (ValueError for a bad op)
    was_lie(conn, cid, case, topic, kind)        the soul's OWN truth for one testimony (never prose)
    finding_true(conn, case, entry)              a finding is true unless it names a soul who is no
                                                  real doer (a bent report names the WRONG soul; the
                                                  report itself carries no bent mark, so this is the test)
    contradicts(conn, case, soul, topic, kind, ev)   does this evidence REALLY gainsay this claim?
    cracked(conn, cid, case_id, topic)           did the lord already break him on this topic?
    press(conn, pid, present, case_id, item_key, evidence_key, ears) -> {ok, reason, outcome, line,
                                                  soul, topic}   KEYED: the same press never rolls twice

THE CONTRADICTS TABLE (a confront needs it; otherwise the confront HOLDS, no crack). `ev` is
{src: t|f, kind, by, who, doer, c}: a testimony's claim kind + refs, or a finding's k + c.
Negative / non-evidential items NEVER contradict: dont_know, refuse, deny, told, silent, cover,
elsewhere, confess, a suspect / unmask finding (bare opinion: closes the bent-report oracle), a
finding or claim naming no one. A culprit-naming finding on a RUMOUR deed is false (no real doer).
  claim (the soul's own)                          contradicted by evidence that bears on the SAME soul
  whereabouts / who_with: elsewhere, with,        a `present` finding naming him; a testimony `with`
    dont_know                                      naming him (who), `saw` naming him (doer), or his
                                                   own `at`
  deny / dont_know (any topic), BY A REAL DOER    a `saw` testimony or `witness` finding naming him; a
                                                   `record` testimony by him; `keys` (testimony or
                                                   finding) including him, on a chest matter
  keys: keys (an office-holder list)              a keys testimony / finding whose list DIFFERS
"""
import json
import re
import zlib

BOARD_MAX = 1100            # one Kuzu string; far under the 1.5 KB wedge line
_KEY = re.compile(r"^[tf][0-9a-f]{8}$")
PRESS_COST = (-6, -4)       # opinion, trust of the lord when an honest soul is pressed
CONFRONT_COST = (-10, -6)
_SOUL = {"b": 1, "d": 1}


def _crc(s):
    return f"{zlib.crc32(str(s).encode('utf-8')):08x}"


def item_key_t(deed_id):
    return "t" + _crc(deed_id)


def item_key_f(entry):
    return "f" + _crc(json.dumps(entry, separators=(",", ":"), sort_keys=True))


def _h01(key):
    return (zlib.crc32(key.encode()) % 100_000) / 100_000.0


# ------------------------------------------------------------------ the board column

def _raw(conn, case_id):
    try:
        from db import justice_engine as je
        je.ensure_schema(conn)
        row = je._one(conn, "MATCH (k:CaseNode {id: $i}) RETURN coalesce(k.board, '')", {"i": case_id})
        b = json.loads(row[0]) if row and row[0] else {}
    except Exception:
        b = {}
    b = b if isinstance(b, dict) else {}
    return {"t": dict(b.get("t") or {}), "l": [list(x) for x in b.get("l") or () if len(x) == 3],
            "m": dict(b.get("m") or {}), "p": list(b.get("p") or [])}


def _size(b):
    return len(json.dumps(b, separators=(",", ":")).encode("utf-8"))


def _fit(b):
    """Trim stale NOTES to BOARD_MAX bytes: oldest links, then oldest tags, then marks. The press
    records ("p") are NEVER evicted by notes: a trimmed press record would let him press again for free
    (apply_op refuses a new note when the board is full instead)."""
    while _size(b) > BOARD_MAX and b["l"]:
        b["l"].pop(0)
    for k in ("t", "m"):
        while _size(b) > BOARD_MAX and b[k]:
            b[k].pop(next(iter(b[k])))
    return b


def _save(conn, case_id, b):
    from db import justice_engine as je
    b = _fit(b)
    # never NULL at write (Kuzu law): '' is the empty board
    j = json.dumps(b, separators=(",", ":")) if any(b.values()) else ""
    conn.execute("MATCH (k:CaseNode {id: $i}) SET k.board = $b", {"i": case_id, "b": j})
    return b


def _public(b):
    return {"tags": dict(b["t"]), "links": [list(x) for x in b["l"]], "marks": dict(b["m"])}


def board_of(conn, case_id):
    return _public(_raw(conn, case_id))


def apply_op(conn, case_id, body, keys, cids):
    """One board op from the client -> the public board. `keys` = the item keys of the case's file,
    `cids` = its suspects' ids. ValueError for an op or value that is not allowed."""
    body = body if isinstance(body, dict) else {}
    op = str(body.get("op") or "")
    b = _raw(conn, case_id)
    before = _size(b)
    if op == "tag":
        k, v = str(body.get("key") or ""), str(body.get("value") or "")
        if k not in keys or (v and v not in _SOUL):
            raise ValueError("no such card or tag")
        b["t"].pop(k, None)
        if v:
            b["t"][k] = v
    elif op in ("link", "unlink"):
        x, y = str(body.get("a") or ""), str(body.get("b") or "")
        rel = str(body.get("rel") or "")
        if x == y or x not in keys or y not in keys or (op == "link" and rel not in ("c", "s")):
            raise ValueError("no such pair of cards")
        b["l"] = [e for e in b["l"] if {e[0], e[1]} != {x, y}]
        if op == "link":
            b["l"].append([x, y, rel])
    elif op == "mark":
        c, v = str(body.get("cid") or ""), str(body.get("value") or "")
        if c not in cids or (v and v not in ("s", "g", "c")):
            raise ValueError("no such suspect or mark")
        b["m"].pop(c, None)
        if v:
            b["m"][c] = v
    else:
        raise ValueError("unknown board op")
    if _size(b) > BOARD_MAX and _size(b) > before:      # unlink / clearing a stale key stay allowed
        raise ValueError("your notes on this case are full")
    return _public(_save(conn, case_id, b))


# ------------------------------------------------------------------ the soul's own truth

def was_lie(conn, cid, case, topic, kind):
    """Was this testimony a lie, read from the SOUL'S OWN TRUTH (testimony's holds logic), never prose:
    a cover always; deny by a real doer; dont_know while he truly holds something on the topic;
    elsewhere while he is on the roster. Everything else (at, with, saw, told, keys, record, confess,
    refuse) is what he holds. A real doer's dont_know on what_saw / whereabouts / who_with is a lie."""
    from db import case_trail, testimony as ty
    if kind == "cover":
        return True
    if kind in ("elsewhere", "with") and any(o["kind"] == kind for o in ty._covers(case, cid, topic)):
        return True         # C7a: an answer drawn from his own prepared cover (an agreed alibi) - a plain claim, a lie
    if kind == "saw" and topic == "what_saw" and ty._bought(case, cid, conn):
        return True         # a bought witness's sighting: the lie, though it reads like any other
    did = case.get("deed_id") or ""
    if kind == "deny":
        return ty._is_doer(conn, cid, did)
    tr = case_trail.trail_of(conn, did)
    if kind == "elsewhere":
        return cid in (tr.get("present") or [])
    if kind == "dont_know":
        # a real doer knows his own act: his dont_know on what he saw / where he was / who was with
        # him IS a lie (testimony._holds strips the doers, so it would read him honest)
        if topic in ("what_saw", "whereabouts", "who_with") and ty._is_doer(conn, cid, did):
            return True
        holds = ty._holds(conn, cid, case, topic, tr, ty._held(conn, cid, did))
        return any(o["kind"] != "dont_know" for o in holds)
    return False


def finding_true(conn, case, f):
    """A finding is true unless it names a soul who is no real doer (an officer who bends his report
    names the WRONG soul; the entry carries no bent mark). Kinds that name no culprit are true."""
    from db import deeds
    if f.get("k") not in ("suspect", "unmask", "witness") or not f.get("c"):
        return True
    did = case.get("deed_id") or ""
    d = deeds.get(conn, did) if did else None
    if not d:
        return True
    if d.get("rumour"):         # a rumour has no real doer: a finding naming a culprit is false
        return False
    doers = {c for c, r in deeds.involved(conn, did) if r in deeds.DOER_ROLES}
    return bool(doers & set(f["c"]))


def _ev_norm(src, kind, by, facts_or_c, r="", t=""):
    """-> the evidence dict contradicts() reads. A testimony: facts list; a finding: its `c` list (+ r, t)."""
    ev = {"src": src, "kind": kind, "by": by, "who": [], "doer": [], "c": [],
          "r": str(r or ""), "t": str(t or "")}
    if src == "t":
        for f in facts_or_c:
            k, _s, v = str(f).partition(":")
            if k in ("who", "doer") and v:
                ev[k].append(v)
    else:
        ev["c"] = list(facts_or_c or ())
    return ev


_COIN_CRIMES = frozenset({"theft", "embezzlement", "housebreak", "cutpurse", "pickpocket", "robbery", "smuggling", "forestalling"})
_WITCH_CRIMES = frozenset({"heresy", "poison"})
_VIOLENT_CRIMES = frozenset({"murder", "slaying", "bite", "vampire_bite", "assault", "violence", "brawl", "duel"})


def _item_blob(conn, iid):
    try:
        from db import justice_engine as je
        row = je._one(conn, "MATCH (i:ItemNode {id: $i}) RETURN i.name, coalesce(i.bonus, ''), i.blob", {"i": iid}) if iid else None
        b = json.loads(row[2] or "{}") if (row and row[2]) else {}
        return (str(row[0] or ""), str(row[1] or ""), b if isinstance(b, dict) else {}) if row else ("", "", {})
    except Exception:
        return "", "", {}


def _known_linked(conn, case, d, det, pid=""):
    """Player-known souls tied to this case (zero-oracle: NEVER raw tr['present'], det['cover'],
    'unmask', or undelivered officer findings)."""
    import cases_api
    from db import justice_engine as je, officer_missions as om
    kid = case.get("id") or ""
    viewer = str(pid or ((det.get("inquiry") or {}).get("by") or "") or je._player_cid(conn) or "")
    linked = {case.get("victim_id") or "", (d or {}).get("victim_id") or ""}
    if case.get("state") != "inquiry" and not je.face_pending(case):
        linked.add(case.get("accused_id") or "")
    found = [f for f in (det.get("found") or ())
             if isinstance(f, dict) and f.get("k") not in ("", "watch", "unmask")]
    if found:
        _dlv, _pend = [], []
        if viewer and kid:
            try:
                _sort = {"search": "search", "watch": "watch", "read_letters": "letters"}
                for m in om._missions(om._fe()._load_state(conn)):
                    if (m.get("kind") in ("inquire", "search", "watch", "read_letters")
                            and m.get("case_id") == kid and m.get("owner_pid") == viewer):
                        mk = (m.get("officer_cid"), _sort.get(m.get("kind"), "inquire"), int(m.get("started_day") or 0))
                        if m.get("state") == "done" and cases_api._report_received(conn, m):
                            _dlv.append(mk)
                        elif m.get("state") in om.ACTIVE or m.get("state") == "done":
                            _pend.append(mk)
            except Exception:
                pass
        for f in found:
            by, fd = str(f.get("by") or ""), int(f.get("d") or 0)
            sorts = cases_api._FINDING_SORTS.get(f.get("k"), ("inquire",))
            ok_dlv = (bool(viewer) and by == viewer) or (
                any(x[0] == by and x[1] in sorts and x[2] <= fd for x in _dlv)
                and not any(x[0] == by and x[1] in sorts and x[2] <= fd for x in _pend))
            if ok_dlv:
                linked.update(str(c) for c in (f.get("c") or ()) if c)
                if f.get("k") in ("witness", "witness_unknown", "silent") and f.get("r"):
                    linked.add(str(f["r"]))
    if viewer and kid:
        for _did, actor, fs in _testimony_rows(conn, viewer, kid):
            _t, ck = _decode(fs)
            if ck in ("saw", "at", "confess") and actor:
                linked.add(str(actor))
            for ft in fs:
                k_, _s, v_ = str(ft).partition(":")
                if k_ in ("who", "doer") and v_:
                    linked.add(v_)
    linked.discard("")
    return linked


def _tied_finding(conn, case, did, d, tr, soul, ev, *, pid=""):
    """Does physical/watch finding `ev` structurally tie `soul` to this case? -> (ok, crisp_reason)."""
    from db import justice_engine as je, search as _srch
    ek, iid, named = ev["kind"], str(ev.get("r") or ""), set(ev.get("c") or ())
    ck, dk = str(case.get("crime") or (d or {}).get("crime_key") or "").lower(), str((d or {}).get("kind") or "").lower()
    det = case.get("detail_obj") or {}
    is_w = ck in _WITCH_CRIMES or dk in _WITCH_CRIMES or dk.startswith("witch_") or bool(det.get("witchcraft") or det.get("maleficia"))
    is_c = ck in _COIN_CRIMES or dk in _COIN_CRIMES
    if ek == "item":
        if not iid: return False, "That finding names no thing to tie to the matter."
        nm, bon, b = _item_blob(conn, iid)
        is_tally = b.get("book_type") == "hidden_tally"
        if soul not in named and not (is_tally and str(b.get("steward_cid") or "") == soul):
            return False, "That thing was not found in their keeping."
        tied = (iid in (tr.get("items") or ()) or (did and str(b.get("stolen_deed") or "") == did)
                or (is_tally and is_c) or (is_w and bool(_srch.witch_evidence_kind(nm, b, bon)))
                or ((ck in _VIOLENT_CRIMES or dk in _VIOLENT_CRIMES) and isinstance(b.get("stain"), dict) and b["stain"].get("kind") == "blood"))
        return (True, "") if tied else (False, "Nothing ties that thing to this matter.")
    if ek == "witchcraft":
        if soul not in named: return False, "Those witching goods were not found in their keeping."
        if not is_w: return False, "Witching goods do not speak to this matter."
        if iid:
            nm, bon, b = _item_blob(conn, iid)
            if (nm or bon or b) and not _srch.witch_evidence_kind(nm, b, bon):
                return False, "That item bears no mark of witchcraft."
        return True, ""
    if ek == "hidden_tally":
        _nm, _bon, b = _item_blob(conn, iid) if iid else ("", "", {})
        if soul not in named and not (b.get("book_type") == "hidden_tally" and str(b.get("steward_cid") or "") == soul):
            return False, "That hidden tally was not in their keeping."
        return (True, "") if (is_c or b.get("book_type") == "hidden_tally") else (False, "A private tally does not speak to this matter.")
    if ek == "box":
        if soul not in named: return False, "That strongbox is not theirs."
        amt = next((int(f[6:]) for f in ((d or {}).get("facts") or ()) if str(f).startswith("pence:") and str(f)[6:].isdigit()),
                   int((tr.get("record") or {}).get("short") or 0))
        if not is_c and amt <= 0 and (tr.get("means") or {}).get("kind") not in ("chest", "forced"):
            return False, "Coin in a strongbox does not speak to this matter."
        coin = int(iid) if iid.isdigit() else 0
        if coin <= 0: return False, "An empty strongbox proves nothing against them."
        return (True, "") if coin >= (min(amt, 24) if amt > 0 else 24) else (False, "Too little coin was found in their box to gainsay them.")
    if ek == "watch":
        watched, pl = str(ev.get("t") or ev.get("target") or ""), iid.lower()
        if soul != watched and soul not in named:
            return False, "The watch neither followed them nor placed them in that company."
        if not pl.strip() and not named: return False, "The watch turned up nothing of note."
        if "after dark" in pl or "at night" in pl: return True, ""
        for lid in (x for x in (tr.get("room"), tr.get("place"), (d or {}).get("place_id")) if x):
            row = je._one(conn, "MATCH (l:LocationNode {id: $i}) RETURN l.name", {"i": lid})
            lnm = str((row[0] if row else "") or "").strip().lower()
            if lnm and (lnm in pl or (lnm.startswith("the ") and lnm[4:] in pl)):
                return True, ""
        others = ({watched} | named) - {soul, ""}
        linked = _known_linked(conn, case, d, det, pid=pid)
        return (True, "") if (others & linked) else (False, "The watch saw nothing tying them to this matter.")
    return False, "That finding does not gainsay their denial."


def contradiction_check(conn, case, soul, topic, kind, facts, ev, *, pid=""):
    """Does `ev` REALLY gainsay (soul, topic, kind)? -> (ok: bool, reason: str). Structural reasons
    depend only on the cards and public case facts (NEVER on whether `soul` is a doer or a report is bent)."""
    from db import case_trail, deeds, testimony as ty
    ek = str((ev or {}).get("kind") or "")
    if ek in ("dont_know", "refuse", "deny", "told", "silent", "cover", "elsewhere", "confess"):
        return False, "That word proves nothing against what they said."
    if ek in ("suspect", "unmask"): return False, "An officer's suspicion is no proof against a denial."
    if ek in ("witness_unknown", "saw_unknown"): return False, "A glimpse of an unnamed figure does not tie them to it."
    did = case.get("deed_id") or ""
    tr = case_trail.trail_of(conn, did) if did else {}
    named = set(ev.get("who") or ()) | set(ev.get("doer") or ()) | set(ev.get("c") or ()) | ({str(ev["t"])} if ek == "watch" and ev.get("t") else set())
    if kind == "keys":
        mine, theirs = {f[4:] for f in facts if f.startswith("who:")}, set(ev.get("who") or ()) | set(ev.get("c") or ())
        if ek != "keys": return False, "Only another account of the keys gainsays who held them."
        return (True, "") if (mine and theirs and mine != theirs) else (False, "Both accounts name the same keyholders.")
    if kind in ("elsewhere", "with", "dont_know") and topic in ("whereabouts", "who_with"):
        if (ek == "present" and soul in (ev.get("c") or ())) or (ek in ("with", "saw") and soul in named) or (ek == "at" and ev.get("by") == soul and ev.get("src") == "t"):
            return True, ""
        if ek == "watch":
            return _tied_finding(conn, case, did, deeds.get(conn, did) if did else None, tr, soul, ev, pid=pid)
        if kind == "with":      # C7a: the ACCOMPLICE can be confronted - he was not at the scene, his companion was
            mates = {f[4:] for f in facts if f.startswith("who:") and f[4:]}
            if mates and soul not in (tr.get("present") or ()):
                if ((ek == "present" and bool(mates & set(ev.get("c") or ())))
                        or (ek == "saw" and bool(mates & (set(ev.get("who") or ()) | set(ev.get("doer") or ()))))
                        or (ek == "at" and ev.get("src") == "t" and ev.get("by") in mates)):
                    return True, ""
        if not (kind == "dont_know" and ek in ("item", "witchcraft", "hidden_tally", "box", "record", "keys", "witness")):
            return False, "That does not place them where they deny being."
    if kind == "saw" and topic == "what_saw":
        if ek != "present" or ev.get("src") != "f":
            return False, "Only a count of who was at the place gainsays what they claim to have seen."
        roster = tr.get("present")
        return (True, "") if (bool(roster) and soul not in roster) else (
            False, "That finding places them at the scene, not elsewhere." if soul in (ev.get("c") or ()) else "")
    if kind in ("deny", "dont_know"):
        d = deeds.get(conn, did) if did else None
        if ek in ("saw", "witness"):
            if soul not in named: return False, "That witness did not name them."
        elif ek == "record":
            if not tr.get("record"): return False, "The roll shows no entry bearing on this matter."
        elif ek == "keys":
            if (tr.get("means") or {}).get("kind") != "chest": return False, "Keys to the chest do not bear on this matter."
            if soul not in named: return False, "They are not named among the keyholders."
        elif ek in ("item", "witchcraft", "hidden_tally", "box", "watch"):
            ok, why = _tied_finding(conn, case, did, d, tr, soul, ev, pid=pid)
            if not ok: return False, why
        else:
            return False, "That finding does not gainsay their denial."
        return (True, "") if ty._is_doer(conn, soul, did) else (False, "")
    return False, "Those two lines do not gainsay each other."


def contradicts(conn, case, soul, topic, kind, facts, ev):
    """Does `ev` REALLY gainsay the claim (soul, topic, kind)? Structural, never prose; the table is in
    the module docstring. Fail-closed: anything unlisted does not contradict."""
    return contradiction_check(conn, case, soul, topic, kind, facts, ev)[0]


def cracked(conn, cid, case_id, topic):
    """Has the lord already broken this soul on this topic of this case? (his false_witness deed
    carries the lord / topic facts; that deed IS the record)."""
    try:
        from db import deeds
        rows = deeds._rows(
            conn, "MATCH (c:Character {id: $c})-[:INVOLVED_IN {role: 'actor'}]->(d:Deed {kind: 'false_witness'}) "
                  "WHERE d.ref_id = $k RETURN d.facts ORDER BY d.id", {"c": cid, "k": case_id})
        # the lord's private press (fact "lord", on this topic), or a break on the OATH before the court
        # (fact "oath", C5g-1 / C5i: no lie left to hold, on any topic)
        return any(("oath" in (r[0] or "").split(",")) or
                   ("lord" in (r[0] or "").split(",") and f"topic:{topic}" in (r[0] or "").split(","))
                   for r in rows)
    except Exception:
        return False


# ------------------------------------------------------------------ press / confront

def _testimony_rows(conn, pid, case_id):
    """[(deed id, actor cid, facts list)] of the testified deeds on the case the lord holds."""
    from db import deeds
    rows = deeds._rows(
        conn, "MATCH (p:Character {id: $p})-[:KNOWS_DEED]->(d:Deed) WHERE d.kind = 'testified' "
              "AND d.ref_id = $k RETURN d.id, d.facts ORDER BY d.minute, d.id", {"p": pid, "k": case_id})
    out = []
    for did, facts in rows:
        a = deeds._rows(conn, "MATCH (c:Character)-[r:INVOLVED_IN]->(d:Deed {id: $d}) WHERE r.role = 'actor' "
                              "RETURN c.id ORDER BY c.id", {"d": did})
        out.append((did, a[0][0] if a else "", [f for f in (facts or "").split(",") if f]))
    return out


def _decode(facts):
    topic = next((f[6:] for f in facts if f.startswith("topic:")), "")
    kind = next((f[6:] for f in facts if f.startswith("claim:")), "")
    return topic, kind


def _cost(conn, soul, lord, cost):
    from db.drama_engine import _bump_edge
    _bump_edge(conn, soul, lord, "OPINION_OF", cost[0])
    _bump_edge(conn, soul, lord, "TRUST_OF", cost[1])


def _p_crack(conn, lord, soul, confront):
    """The keyed odds: the lord's skill (his best of diplomacy / intrigue - the intimidating tongue)
    against the soul's boldness and deceit. A TRUE confrontation breaks far more often."""
    from db import skills, temperament, deeds
    mine = max(skills.skill_of(conn, lord, "diplomacy"), skills.skill_of(conn, lord, "intrigue"))
    tr = {str(t).strip().lower() for t in deeds._traits(conn, soul)[0]}      # as testimony.tell_well
    his = (skills.skill_of(conn, soul, "intrigue") + 3 * ("deceitful" in tr) + 3 * ("schemer" in tr)
           - 3 * ("honest" in tr))
    bold = int(temperament.values_of(conn, soul).get("boldness") or 0)
    base = 0.65 if confront else 0.25
    p = base + (mine - his) / 40.0 - bold / 200.0
    try:       # CASES C6c-1: a soul held in the cells cracks the more easily
        from db import dungeon
        if dungeon.edge_of(conn, soul):
            p += 0.10
    except Exception:
        pass
    return max(0.35, min(0.95, p)) if confront else max(0.05, min(0.6, p))


def press(conn, pid, present, case_id, item_key, evidence_key=None, ears=()):
    """The lord presses one testimony (or, with `evidence_key`, puts a linked card against it).
    -> {ok, reason, soul, topic, outcome: crack|hold|stung, line}. Applies the outcome (the deed, the
    regard, the press record); the caller carries `line` to the soul's turn. Never raises."""
    try:
        return _press(conn, pid, set(present or ()), case_id, item_key, evidence_key, ears)
    except Exception as exc:
        print(f"[case_board] press skipped: {exc}")
        return {"ok": False, "reason": "that cannot be put to him now"}


def _press(conn, pid, present, case_id, item_key, evidence_key, ears):
    import dialogue_dynamic_ext as ddx
    import justice_api
    import cases_api
    from db import justice_engine as je, deeds
    if case_id not in {k["case_id"] for k in cases_api.known_cases(conn, pid)}:
        return {"ok": False, "reason": "unknown case"}
    case = je.case_of(conn, case_id)
    rows = _testimony_rows(conn, pid, case_id)
    hit = next((r for r in rows if item_key_t(r[0]) == item_key), None)
    if not hit or hit[1] not in present:
        return {"ok": False, "reason": "not a testimony of anyone here"}
    did, soul, facts = hit
    topic, kind = _decode(facts)
    b = _raw(conn, case_id)
    confront = bool(evidence_key)
    ev_true, ev_words, ev_n = False, "", None
    ev_canon = ""
    namer = deeds.viewer_namer(conn, pid)
    if confront:
        if not any({e[0], e[1]} == {item_key, evidence_key} and e[2] == "c" for e in b["l"]):
            return {"ok": False, "reason": "you have not set those against each other"}
        ev = next((r for r in rows if item_key_t(r[0]) == evidence_key), None)
        if ev:
            et, ek = _decode(ev[2])
            ev_true = not was_lie(conn, ev[1], case, et, ek)
            ev_n = _ev_norm("t", ek, ev[1], ev[2])
            ev_canon = f"{ev[1]}|{et}|{ek}"
            ev_words = ddx.fill(ddx.DYN_EVIDENCE_SAID, who=namer(ev[1]) or "someone")
        else:
            f = next((f for f in case["detail_obj"].get("found") or []
                      if isinstance(f, dict) and item_key_f(f) == evidence_key), None)
            if not f:
                return {"ok": False, "reason": "no such evidence"}
            ev_true = finding_true(conn, case, f)
            ev_n = _ev_norm("f", f.get("k") or "", f.get("by") or "", f.get("c"),
                            r=f.get("r") or "", t=f.get("t") or "")
            ev_canon = evidence_key
            ev_words = ddx.fill(ddx.DYN_EVIDENCE_FOUND, who=namer(f.get("by") or "") or "an officer")
    matter = justice_api.matter_of(case.get("crime") or "")
    lie = was_lie(conn, soul, case, topic, kind)
    c_ok, c_why = contradiction_check(conn, case, soul, topic, kind, facts, ev_n, pid=pid) if (confront and ev_n) else (True, "")
    # KEYED on the soul / topic / evidence, NOT the card (a re-asked topic mints a fresh card each time)
    pkey = _crc(f"{case_id}|{soul}|{topic}|{ev_canon}")
    again = pkey in b["p"] or cracked(conn, soul, case_id, topic)     # a repeat holds: no new roll, no new cost
    reason = ""
    if again:
        outcome = "hold"
        reason = "You have already pressed them on that."
    elif not lie:
        outcome = "stung"
        if confront and not c_ok and c_why:
            reason = c_why
    elif confront and not (ev_true and c_ok):
        outcome = "hold"        # the evidence must be TRUE and REALLY gainsay what he said
        reason = c_why
    else:
        roll = _h01(f"{case_id}|{soul}|{topic}|{ev_canon}|{pid}|press")
        outcome = "crack" if roll < _p_crack(conn, pid, soul, confront) else "hold"
    if not again:
        b["p"].append(pkey)
        _save(conn, case_id, b)
    if not again and outcome != "crack":    # NO ORACLE: liar or honest, the first press costs the same
        _cost(conn, soul, pid, CONFRONT_COST if confront else PRESS_COST)
    if outcome == "crack":
        from db import testimony as _tyh
        hall = _tyh.court_hall(conn, case_id, soul)   # CASES C5i: pressed before the court (the called case)
        side = ""
        if hall is not None:
            # WHO broke decides what it means (CASES C5i): the ACCUSED breaking on a lie CONFESSES in open
            # court (no perjury, no exposure); a DEFENCE liar (hushed, a cover, a false alibi) forswore
            # for the defence (perjury, no victim, nobody exposed); only a PROSECUTION liar (a bought
            # sighting, a tale's maker, a suborned sworn witness) forswore against the accused.
            side = ("accused" if soul == (case.get("accused_id") or "")
                    else "prosecution" if (soul == (case.get("accuser_id") or "")
                                           or _tyh._bought(case, soul, conn)) else "defence")
            now_c = deeds._now(conn)
            listeners = sorted({str(e) for e in hall if e and e != soul})
            if side == "accused":
                _tyh.record(conn, soul, case, topic, {"id": "confess", "kind": "confess", "refs": {}},
                            at_court=True)
            else:
                # SWORN perjury the hall saw (the C5g-1 form: fact "oath", NO "lord" fact - chargeable);
                # each soul in the hall learns it by hearing it, no witness turn queued
                did_fw = deeds.record(
                    conn, "false_witness", soul,
                    victim_id=(case.get("accused_id") or "") if side == "prosecution" else "", crime_key=None,
                    fort_id=case.get("fort_id") or "", county_id=case.get("county_id") or "",
                    minute=now_c, facts=["oath", f"topic:{topic}", f"card:{item_key}"],
                    ref_id=case_id, witnesses=(),
                    deed_id=f"deed_false_witness_{deeds.h(case_id + '|' + soul + '|' + item_key + '|court')}")
                sctx_c = {}
                for h_ in listeners:
                    try:
                        if did_fw:
                            deeds.learn(conn, h_, did_fw, "saw", minute=now_c, feel=False, queue=False,
                                        sctx=sctx_c)
                    except Exception as exc:
                        print(f"[case_board] court crack teach skipped: {exc}")
                if side == "prosecution":       # a bought witness may name who bought him (maybe the lord)
                    je.name_the_buyer(conn, case, soul, listeners, now_c)
        else:
            # a lie to one's LORD in a private questioning is not sworn perjury: victim = the lord, NOT chargeable
            deeds.record(conn, "false_witness", soul, victim_id=pid, crime_key="",
                         fort_id=case.get("fort_id") or "", county_id=case.get("county_id") or "",
                         minute=deeds._now(conn), facts=["lord", f"topic:{topic}", f"card:{item_key}"],
                         ref_id=case_id, witnesses=sorted({str(e) for e in list(ears) + [pid] if e and e != soul}),
                         deed_id=f"deed_false_witness_{deeds.h(case_id + '|' + soul + '|' + item_key + '|' + pid)}")
        try:        # a cracked SWORN witness counts no more (prosecution_witnesses, the moot, the sworn line)
            det = case.get("detail_obj") or {}
            if hall is not None:    # only a PROSECUTION liar's break marks him and exposes the case
                if side == "prosecution":
                    if soul not in (det.get("cracked") or ()):
                        det["cracked"] = (list(det.get("cracked") or ()) + [soul])[-je.CRACKED_CAP:]
                    det["exposed"] = True
                    case["detail_obj"] = je._fit_detail(det)
                    je._save_case_detail(conn, case)
            elif any(isinstance(x, dict) and x.get("cid") == soul for x in det.get("sworn") or ()) \
                    and soul not in (det.get("cracked") or ()):
                det["cracked"] = (list(det.get("cracked") or ()) + [soul])[-je.CRACKED_CAP:]
                case["detail_obj"] = det
                je._save_case_detail(conn, case)
        except Exception as exc:
            print(f"[case_board] sworn crack skipped: {exc}")
        try:        # the MAKER of the tale cracked: the lie is exposed, as a cracked sworn witness exposes it
            from db import testimony as ty
            if ty._maker(conn, case, soul):
                je.mark_exposed(conn, case.get("deed_id") or "")
        except Exception as exc:
            print(f"[case_board] maker crack skipped: {exc}")
    name = ("CONFRONT_" if confront else "PRESS_") + outcome.upper()
    slots = {"matter": matter, "evidence": ev_words}
    const = getattr(ddx, "DYN_" + name)
    keep = {"DYN_PRESS_CRACK": ("matter",), "DYN_PRESS_HOLD": ("matter",), "DYN_PRESS_STUNG": ("matter",),
            "DYN_CONFRONT_CRACK": ("evidence", "matter"), "DYN_CONFRONT_HOLD": ("evidence", "matter"),
            "DYN_CONFRONT_STUNG": ("evidence",)}["DYN_" + name]
    line = ddx.fill(const, **{k: slots[k] for k in keep})
    if confront and outcome == "hold" and reason and not again:
        line = f"{line} {reason}"
    return {"ok": True, "reason": reason, "soul": soul, "topic": topic, "outcome": outcome, "line": line}
