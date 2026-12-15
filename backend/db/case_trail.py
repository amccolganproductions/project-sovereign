"""CASE TRAILS (cases epic C3, plan ~/.claude/plans/cases-and-evidence.md §10b).

At the moment a crime deed is minted, the engine that minted it calls `lay` once, and the act's
TRAIL is written on the deed: what the act really left in the world, for an investigation to find
later (C5a onward reads it through `trail_of`). No case exists yet at that moment, so the trail
lives on the Deed (`Deed.trail_data`, a small JSON), like the deed itself the truth of what happened.
Who KNOWS each part is still the knower's own: a witness's KNOWS_DEED edge, the item in a chest,
the souls listed as present (each knows whom he saw there), the clerks listed in `record.known_by`.

    {"v": 1, "spec": "steward_skim", "place": ..., "room": ..., "minute": ...,
     "present": [cid...],                   # opportunity: who was there at that minute (LIVE sites)
     "means": {"kind": "chest"|"door"|"forced"|"office", "id", "title_id", "holders": [cid...],
               "office_holders": [cid...],    # the PUBLIC custody: seated officers who carry a key
               "key", "stolen_from"},         # (`holders` is ground truth, secret copies included)
     "record": {"mode": "short_render"|"booked_as", "ledger_ids": [...], "entered", "real",
                "short", "known_by": [cid...]},
     "items": [item ids]}                    # what a theft moved (never stamped on the item: the
                                             # item's own blob is rewritten whole by other paths)

RULES (each records a bug class this project has paid for):
- written ONCE: a deed that already carries a trail is returned untouched - no second roster, no
  re-rolled witnesses, no fresh key-holder snapshot on a replayed month or a door crossed twice;
- auto-commit only, never inside a transaction, and FAIL-SOFT: a trail never aborts the pass that
  minted the deed (a print and on);
- small: the JSON is cut to TRAIL_MAX_BYTES (ids are 36-char uuids) by trimming lists, never by slicing the string (a
  rolled-back >1.5 KB string update wedges a Kuzu row);
- the actor, the victim and the witnesses are never trimmed out of `present` (a crowded market
  must not drop the thief from the roster), and every list is sorted by id (no order leaks who
  did it).
"""

import json
import zlib

TRAIL_MAX_BYTES = 1200    # under the 1.5 KB wedge line (and never written inside a transaction)
PRESENT_CAP = 8
HOLDERS_CAP = 6
KNOWN_CAP = 4
LEDGER_CAP = 3
ITEMS_CAP = 4
WITNESS_CAP = 2

# What each spec leaves (documentation for readers and builders; `lay` takes the parts as given).
#   witness "site": the site already chose its witnesses; "lay": the site rolls them with `pick`
#   and passes them in `witnesses`.
TRAIL_SPECS = {
    "steward_skim": {"witness": "site", "means": "chest", "record": "short_render | booked_as"},
    "reeve_skim":   {"witness": "site", "means": "office", "record": "short_render"},
    "housebreak":   {"witness": "lay", "means": "forced"},
    "stolen_key":   {"witness": "lay", "means": "door", "present": "live"},
    "cutpurse":     {"witness": "site", "present": "live"},
    "ring_cut":     {"witness": "site", "present": "live", "items": "keys"},
    "caught_theft": {"witness": "site", "present": "live", "items": "item"},
    "pick_lock":    {"witness": "lay", "means": "forced", "present": "live"},
    "found_slain":  {"witness": "none", "present": "live"},     # C8: a killing no one saw
    # crime-flow H, the forge's opening whodunnits (db/opening_crimes.py): `present` is the
    # schedule's roster near the room at that minute (>= 2 besides the doer, or none); no record
    # (the chest's draw is booked by no one: a `booked_as` line's `by` would name the thief)
    "chest_short":   {"witness": "none", "means": "chest", "present": "schedule"},
    "chamber_theft": {"witness": "none", "present": "schedule", "items": "item"},
}


def _one(conn, q, params=None):
    res = conn.execute(q, params or {})
    return res.get_next() if res.has_next() else None


def _ids(seq, cap=None):
    out = sorted({str(c) for c in (seq or ()) if c})
    return out[:cap] if cap else out


def pick(deed_id, candidates, chance, cap=WITNESS_CAP, salt="eye"):
    """The candidates who noticed, by a keyed die per soul (replay-safe: the same deed and soul
    always roll the same), at most `cap`, sorted. `chance` is 0..1."""
    hit = []
    for c in _ids(candidates):
        roll = (zlib.crc32(f"{deed_id}|{salt}|{c}".encode()) & 0xFFFFFFFF) / 2 ** 32
        if roll < float(chance):
            hit.append(c)
    return hit[:cap]


def _present(present, keep, wit=()):
    """The roster at the place: the `keep` souls who WERE there (actor, victim - an owner away in
    another room is not stamped present) and the witnesses (who were, by definition) always,
    then the other co-present souls by id up to PRESENT_CAP; sorted by id."""
    here = set(_ids(present))
    keep = _ids([c for c in (keep or ()) if c in here] + list(wit or ()))
    rest = [c for c in sorted(here) if c not in keep]
    return sorted(keep + rest[:max(0, PRESENT_CAP - len(keep))])


def _fit(trail, keep=()):
    """Trim the lists (never slice the string) until the JSON fits TRAIL_MAX_BYTES: the roster's
    EXTRAS first (a kept soul - the doer, the victim, a witness - is never cut), then the key
    holders, the clerks who know, the ledger ids, and the things taken last (the best evidence).
    An emptied list is dropped."""
    keep = set(keep or ())
    order = (("present", None), ("means", "holders"), ("means", "office_holders"),
             ("record", "known_by"),
             ("record", "ledger_ids"), ("items", None))
    s = json.dumps(trail, separators=(",", ":"), sort_keys=True)
    while len(s.encode("utf-8")) > TRAIL_MAX_BYTES:
        cut = False
        for top, sub in order:
            box = trail.get(top) if sub else trail
            key = sub or top
            lst = box.get(key) if isinstance(box, dict) else None
            if not isinstance(lst, list) or not lst:
                continue
            drop = [c for c in lst if c not in keep] if key == "present" else list(lst)
            if not drop:
                continue
            lst.remove(drop[-1])
            if not lst:
                box.pop(key)
            cut = True
            break
        if not cut:
            return None
        s = json.dumps(trail, separators=(",", ":"), sort_keys=True)
    return s


def trail_of(conn, deed_id):
    """The deed's trail ({} when it has none, or the world predates the column)."""
    if not deed_id:
        return {}
    try:
        row = _one(conn, "MATCH (d:Deed {id: $d}) RETURN d.trail_data", {"d": deed_id})
    except Exception:
        return {}
    try:
        t = json.loads(row[0] or "{}") if row else {}
    except (TypeError, ValueError):
        return {}
    return t if isinstance(t, dict) else {}


def deeds_of_item(conn, item_id):
    """The deed ids whose trail lists `item_id` among what was taken, plus the deed the item's own
    blob names (`stolen_deed`: key_deeds stamps every key of a cut ring, and a ring can carry more
    keys than a trail's ITEMS_CAP), sorted (a search that finds the thing asks this; rare, so a
    scan of the trails is fine)."""
    if not item_id:
        return []
    out = set()
    try:
        res = conn.execute("MATCH (d:Deed) WHERE d.trail_data <> '' AND d.trail_data CONTAINS $i "
                           "RETURN d.id, d.trail_data ORDER BY d.id", {"i": str(item_id)})
        while res.has_next():
            did, raw = res.get_next()
            try:
                t = json.loads(raw or "{}")
            except (TypeError, ValueError):
                continue
            if str(item_id) in (t.get("items") or ()):
                out.add(did)
    except Exception:
        pass
    try:
        row = _one(conn, "MATCH (x:ItemNode {id: $i}) RETURN x.blob", {"i": str(item_id)})
        b = json.loads(row[0] or "{}") if row else {}
        if isinstance(b, dict) and b.get("stolen_deed"):
            out.add(str(b["stolen_deed"]))
    except Exception:
        pass
    return sorted(out)


def lay(conn, deed_id, spec, *, place="", room="", minute=None, present=(), keep=(),
        means=None, record=None, items=(), witnesses=()):
    """Write the trail of `deed_id` ONCE and teach `witnesses` ([(cid, via)], via 'saw' or
    'saw_unknown', already rolled by the site with `pick`). `present`: the souls at the place at
    that minute (LIVE sites only; a daily-pass site at a past minute passes none). `keep`: souls
    never trimmed from `present` (actor, victim; witnesses are added). `items` must be real
    ItemNode ids (a synthetic 'purse_<cid>' is dropped). -> the trail dict ({} on any failure or
    when the deed does not exist). An existing trail is returned untouched."""
    if not deed_id:
        return {}
    try:
        row = _one(conn, "MATCH (d:Deed {id: $d}) RETURN d.trail_data", {"d": deed_id})
    except Exception as exc:
        print(f"[case_trail] {deed_id}: no trail column ({exc})")
        return {}
    if not row:
        return {}
    if row[0]:
        try:
            old = json.loads(row[0])
            return old if isinstance(old, dict) else {}
        except (TypeError, ValueError):
            return {}
    wit = [(str(c), v) for c, v in (witnesses or ()) if c and v in ("saw", "saw_unknown")]
    trail = {"v": 1, "spec": str(spec or "")}
    if place:
        trail["place"] = str(place)
    if room:
        trail["room"] = str(room)
    if minute is not None:
        trail["minute"] = int(minute)
    # Only a LIVE roster makes a `present` list: `keep` protects souls inside one, it never makes
    # one (Neon C3 diff review: a daily-pass burglary passing only keep=[thief, victim] wrote a
    # roster naming exactly the burglar - the whodunnit spoiled).
    if present:
        trail["present"] = _present(present, keep, [c for c, _v in wit])
    if means:
        m = {k: v for k, v in dict(means).items() if v not in (None, "", [], ())}
        if "holders" in m:
            m["holders"] = _ids(m["holders"], HOLDERS_CAP)
        if "office_holders" in m:       # the PUBLIC custody (seated officers), apart from `holders`
            m["office_holders"] = _ids(m["office_holders"], HOLDERS_CAP)
        if m:
            trail["means"] = m
    if record:
        r = {k: v for k, v in dict(record).items() if v not in (None, "", [], ())}
        if "known_by" in r:
            r["known_by"] = _ids(r["known_by"], KNOWN_CAP)
        if "ledger_ids" in r:
            r["ledger_ids"] = _ids(r["ledger_ids"], LEDGER_CAP)
        if r:
            trail["record"] = r
    real_items = []
    for i in _ids(items):
        if i.startswith("purse_"):
            continue
        try:
            if _one(conn, "MATCH (x:ItemNode {id: $i}) RETURN x.id", {"i": i}):
                real_items.append(i)
        except Exception:
            pass
    if real_items:
        trail["items"] = real_items[:ITEMS_CAP]
    s = _fit(trail, list(keep or ()) + [c for c, _v in wit])
    if s is None:
        print(f"[case_trail] {deed_id}: trail would not fit {TRAIL_MAX_BYTES} bytes; skipped")
        return {}
    try:
        conn.execute("MATCH (d:Deed {id: $d}) SET d.trail_data = $t", {"d": deed_id, "t": s})
    except Exception as exc:
        print(f"[case_trail] {deed_id}: trail write skipped ({exc})")
        return {}
    if wit:
        from db import deeds
        for cid, via in sorted(wit):
            try:
                deeds.learn(conn, cid, deed_id, via, minute, queue=False)
            except Exception as exc:
                print(f"[case_trail] {deed_id}: witness {cid} skipped ({exc})")
    return json.loads(s)


FOUND_SLAIN_BITE = (
    "{victim} was found slain, drained of blood with twin marks at the throat, "
    "and no one knows by whose hand."
)


def found_slain(conn, victim_cid, killer_cid, *, place="", room="", county="", minute=None, present=(), means=""):
    """CASES C8: a killing NO ONE SAW, found. In the player's counties (and never a death the lord
    himself caused) it opens an inquiry on the murder deed, lays a trail (the place, the minute, the
    roster present then) and sends the lord a household word (DYN_FOUND_SLAIN; he holds the deed
    told_unknown, lord_told on delivery). Once per murder deed (the trail is the guard). Fail-soft.
    -> the case id, or ''."""
    try:
        import dialogue_dynamic_ext as ddx
        from db import ai_courts, deeds, rumours, word
        from db import justice_engine as je
        lord = word._player(conn)
        pc = rumours._player_counties(conn)
        ac = ai_courts.active_court_counties(conn)
        co = county or (je.county_of(conn, place or room) if (place or room) else "")
        in_player = bool(lord) and (county in pc or place in pc or co in pc)
        co_id = county if county in ac else (place if place in ac else (co if co in ac else ""))
        npc_lord = "" if in_player else (je._county_lord(conn, co_id)[0] if co_id else "")
        if (lord in (killer_cid, victim_cid)) if in_player else (not npc_lord or npc_lord in (killer_cid, victim_cid)):
            return ""
        did = deeds.death_id(victim_cid)
        if not deeds.get(conn, did) or trail_of(conn, did):
            return ""
        minute = int(minute if minute is not None else deeds._now(conn))
        res = je.open_inquiry(conn, did, investigator_cid="", opened_by="", minute=minute)
        if not res.get("ok"):
            return ""
        # THE ROSTER IS NO ORACLE: never the corpse, and only when at least two living souls
        # besides the killer were there (else a [killer] roster names him); with none the
        # investigator works from other leads.
        others = [c for c in dict.fromkeys(present or ()) if c and c not in (victim_cid, killer_cid)]
        roster = (others + [killer_cid]) if len(others) >= 2 else []
        lay(conn, did, "found_slain", place=place, room=room, minute=minute,
            present=roster, keep=[killer_cid],
            means={"kind": str(means)} if means else None)
        if not in_player:
            deeds.learn(conn, npc_lord, did, "told_unknown", minute, feel=False, queue=False)
            for p in roster[:4]:
                je.note_asked(conn, res["case_id"], p)
            return res["case_id"]
        _fact = (FOUND_SLAIN_BITE.format(victim=word.tok(victim_cid))
                 if str(means or "") == "bite"
                 else ddx.fill(ddx.DYN_FOUND_SLAIN, victim=word.tok(victim_cid)))
        word.send_word(
            conn, facts=[_fact],
            subjects=[victim_cid], origin_id=place or room, scope="auto",
            kind="found_slain", urgent=True, at_minute=minute, deed_id=did,
            case_ids=[res["case_id"]])
        return res["case_id"]
    except Exception as exc:
        print(f"[case_trail] found-slain skipped: {exc}")
        return ""


# ---------------------------------------------------------------------------
# THE CASE BLOCK (cases C4, plan §10c): what a soul holds of the OPEN matters that touch him, for
# the dialogue prompt. Every sentence is a constant of dialogue_dynamic_ext (prompt law); this only
# chooses and fills them. Perception law: only the soul's OWN part of a trail is told him - the
# roster he was on, the roll he reads, the keys he held. Runs on every NPC turn: two queries, then
# per-case lookups for at most CASE_BLOCK_MAX matters.
#
# WHO LEARNS OF A CASE (diff review): an INQUIRY is covert - shown only to the soul who opened it,
# the investigator, a soul it questioned (detail.found) and its accuser, NEVER to one who merely
# holds the deed (the doer included: a culprit by the fire must not learn he is being looked
# into). A CHARGED case (accused / bound_over / tried) is public: the accused, the accuser and
# anyone holding the deed who does not disbelieve it.
# ---------------------------------------------------------------------------
CASE_BLOCK_MAX = 3
CASE_BLOCK_STATES = ("inquiry", "accused", "bound_over", "tried")
CASE_CHARGED_STATES = ("accused", "bound_over", "tried")
_OFFICE_ROLL_READERS = ("chancellor", "steward")


def _detail(raw):
    try:
        d = json.loads(raw or "{}")
    except (TypeError, ValueError):
        return {}
    return d if isinstance(d, dict) else {}


def _inquiry_circle(det):
    """The souls an inquiry has reached: who opened it, its investigator, those it questioned, those the lord asked."""
    inq = det.get("inquiry") or {}
    out = {str(inq.get("by") or ""), str(inq.get("investigator") or "")}
    out |= {str(x) for x in (inq.get("investigators") or ()) if isinstance(x, str)}
    out |= {str(x) for x in (det.get("asked") or ()) if isinstance(x, str)}   # the lord asked him (C5b)
    out |= {str(s.get("cid") or "") for s in (det.get("sworn") or ()) if isinstance(s, dict)}  # C5g-2a
    f = det.get("found")
    if isinstance(f, (list, tuple)):
        for e in f:
            if not isinstance(e, dict):
                continue
            out.add(str(e.get("by") or ""))
            if e.get("k") in ("witness", "witness_unknown", "silent", "unmask"):
                out.add(str(e.get("r") or ""))      # the questioned - never `c`, the one named
    out.discard("")
    return out


def _case_lines(conn, cid, case, tr, now, namer, me, via="", hush=None, omit_truth=False,
                known_text=""):
    import dialogue_dynamic_ext as ddx
    from db import deeds, justice_model
    from db import finance_model as fm
    from db.household_generator import role_key_of
    did = case["deed_id"]
    deed = deeds.get(conn, did) or {}
    spec = justice_model.spec_or_none(case["crime"])
    word = (justice_model.case_word(case["crime"]) if spec
            else str(case["crime"] or deed.get("kind") or "matter").replace("_", " "))
    when = deeds._ago(deed.get("minute") or case["minted"], now) or ddx.DYN_CASE_WHEN_UNKNOWN

    def nm(c):                  # the soul himself is "you", never his own name
        return "you" if c == cid else (namer(c) or "someone")

    if case["accused"]:
        you = case["accused"] == cid     # second person: "you stand charged", never "you stands"
        if case["accuser"]:
            standing = ddx.fill(ddx.DYN_CASE_STANDING_YOU_CHARGED if you
                                else ddx.DYN_CASE_STANDING_CHARGED,
                                **({} if you else {"accused": nm(case["accused"])}),
                                accuser=nm(case["accuser"]))
        else:
            standing = (ddx.DYN_CASE_STANDING_YOU_CHARGED_NOACC if you else
                        ddx.fill(ddx.DYN_CASE_STANDING_CHARGED_NOACC, accused=nm(case["accused"])))
    else:
        standing = ddx.DYN_CASE_STANDING_INQUIRY
    # "the {word}" never doubles an article ("the a wrong against a child")
    what = word if word.lower().startswith(("a ", "an ", "the ")) else f"the {word}"
    matter = ddx.fill(ddx.DYN_CASE_MATTER, what=what, when=when, standing=standing)
    if case.get("state") == "inquiry" and (case.get("det") or {}).get("cold_since"):
        matter = f"{matter} {ddx.DYN_CASE_COLD}"        # C8: nobody has worked it in sixty days
    if case.get("state") == "bound_over" and case.get("court") == "shire":
        try:        # the noble's case: the shire, and the quarter day that will hear it
            from db import shire_session as ss
            stake = ss.player_stake(conn, {"accused_id": case["accused"],
                                           "accuser_id": case["accuser"]})
            matter = f"{matter} " + ddx.fill(ddx.DYN_CASE_AT_SHIRE, day=ss.sitting_words(
                conn, now, case.get("county") or "", stake=stake, case_id=case.get("id") or ""))
        except Exception as exc:
            print(f"[case_trail] the shire's day was not read: {exc}")
    if hush and hush[1] in ("threatened", "asked", "paid", "seal"):
        try:        # a hush still holding rides on the matter, unless known_lines already told it
            tail = ddx.fill(getattr(ddx, "DYN_DEED_HUSH_" + hush[1].upper()),
                            who=nm(hush[0]))
            if tail not in (known_text or ""):
                matter = f"{matter} {tail}"
        except Exception as exc:
            print(f"[case_trail] hush tail skipped: {exc}")
    out = [matter]
    # THE TRUTH LINE: from the REAL cast (`involved`, never the rumour's alleged cast). TRUE only
    # for a real doer of a deed that is not a rumour; FALSE for the accused who is no doer of it,
    # unless the tale matches a crime of his own (as charges_lines does: never call it false).
    if not omit_truth:
        inv = deeds.involved(conn, did) if deed else []
        if not deed.get("rumour") and any(c == cid and r in deeds.DOER_ROLES for c, r in inv):
            out.append(ddx.DYN_MENU_ACCUSED_TRUE)
        elif case["accused"] == cid:
            own_kinds = {d.get("kind") for d in deeds.deeds_of(
                conn, cid, roles=["actor", "partner", "turner"], limit=None, whole=True)
                if not d.get("rumour")}
            if (deed.get("kind") or case["crime"]) not in own_kinds:
                out.append(ddx.DYN_MENU_ACCUSED_FALSE)
    # A WITNESS WHO AGREED TO SWEAR (cases C5g-2a): he knows whether it is true (suborned = not).
    for s in (case.get("det") or {}).get("sworn") or ():
        if isinstance(s, dict) and s.get("cid") == cid:
            from db import go_between, word
            from db import justice_engine as je
            # FR13 N7: the accused as the lord who swore him knows it (an unfaced by-face case names no one)
            shown = je.accused_shown({"accused_id": case["accused"], "detail_obj": case.get("det") or {}})
            who = shown or go_between._alleged(conn, did, None, word.player_id(conn))
            story = ddx.fill(ddx.DYN_SWORN_STORY_SAW, accused=nm(who) if who else "the one named")
            out.append(ddx.fill(ddx.DYN_CASE_SWORN_FALSE if s.get("suborned")
                                else ddx.DYN_CASE_SWORN_TRUE, story=story))
    # AN ALIBI AGREED (cases C7a): the doer knows what he and his accomplice mean to say, the accomplice
    # knows what he agreed to give; neither is true. Read from the structured detail.cover entries.
    try:
        cov = [e for e in ((case.get("det") or {}).get("cover") or ()) if isinstance(e, dict)]
        place_of = {e.get("by"): e.get("place") for e in cov if e.get("claim") == "elsewhere" and e.get("place")}

        def _pname(lid):
            row = _one(conn, "MATCH (l:LocationNode {id: $i}) RETURN l.name", {"i": lid}) if lid else None
            return (row[0] if row and row[0] else "") or "another room"
        from db import case_board
        broke = any(case_board.cracked(conn, cid, case.get("id") or "", t) for t in ("whereabouts", "who_with"))
        for e in ([] if broke else cov):        # a broken alibi is gone: the cracked soul no longer holds the lie
            if e.get("by") != cid or e.get("claim") != "with" or not e.get("who"):
                continue
            other = str(e["who"][0])
            if cid in place_of:
                out.append(ddx.fill(ddx.DYN_CASE_ALIBI_MINE, place=_pname(place_of[cid]), other=nm(other)))
            elif other in place_of:
                out.append(ddx.fill(ddx.DYN_CASE_ALIBI_THEIRS, doer=nm(other), place=_pname(place_of[other])))
    except Exception as exc:
        print(f"[case_trail] alibi lines skipped: {exc}")
    if not tr:
        return out
    rec = tr.get("record") or {}
    means = tr.get("means") or {}
    known_by = rec.get("known_by") or []

    def place_name(lid):
        row = _one(conn, "MATCH (l:LocationNode {id: $i}) RETURN l.name", {"i": lid}) if lid else None
        return (row[0] if row and row[0] else "") or ""

    here = tr.get("present") or []
    if cid in here:
        # only a soul who SAW the deed (as testimony._holds) is handed the doers on the roster;
        # one who saw a face he could not name, or was merely told, is not
        doers = ({c for c, r in deeds.involved(conn, did) if r in deeds.DOER_ROLES}
                 if via != "saw" else set())
        others = [nm(c) for c in here if c != cid and c not in doers]
        where = place_name(tr.get("room")) or place_name(tr.get("place"))
        if others and where:
            out.append(ddx.fill(ddx.DYN_CASE_PRESENT, place=where, who=", ".join(others)))
    if tr.get("spec") == "reeve_skim" and cid in known_by and rec.get("real") is not None:
        town = place_name(tr.get("place"))
        if town:
            out.append(ddx.fill(ddx.DYN_CASE_RENDER_PAID, place=town,
                                real=fm.fmt_lsd(int(rec["real"]))))
    reader = (tr.get("spec") == "steward_skim" and cid in known_by
              and any(role_key_of([r]) in _OFFICE_ROLL_READERS for r in me.get("roles") or ()))
    if reader and rec.get("mode") == "short_render" and rec.get("entered") is not None:
        out.append(ddx.fill(ddx.DYN_CASE_ROLL_SHORT, entered=fm.fmt_lsd(int(rec["entered"]))))
    if rec.get("mode") == "booked_as" and cid in known_by and rec.get("ledger_ids"):
        led = _one(conn, "MATCH (l:LedgerNode {id: $i}) RETURN l.day, l.lines",
                   {"i": rec["ledger_ids"][0]})
        try:
            line = (json.loads(led[1] or "[]") or [{}])[0] if led else {}
        except (TypeError, ValueError, IndexError):
            line = {}
        if isinstance(line, dict) and line.get("label") and line.get("by"):
            from db import finance_facts as ff
            out.append(ddx.fill(ddx.DYN_CASE_ROLL_BOOKED,
                                entered=fm.fmt_lsd(int(rec.get("entered") or 0)),
                                when=ff._fmt_day(led[0]), label=str(line["label"]),
                                by=nm(str(line["by"]))))
    # THE CHEST'S KEYS: only the PUBLIC custody (the seated officers who carry a key), told to an
    # office holder or a councillor of the victim lord. A secret copy is never named.
    keyed = means.get("office_holders") or []
    if means.get("kind") == "chest" and keyed:
        lord = me.get("council_of") or ""
        if cid in keyed or (lord and lord in (deed.get("victim_id"), case.get("victim"))):
            out.append(ddx.fill(ddx.DYN_CASE_KEYS, who=", ".join(nm(h) for h in keyed)))
    # THE DOOR'S KEY: a soul who SAW it used, or the owner once he has MISSED it - never an
    # oblivious owner (he would learn his key was stolen from the case block).
    if means.get("kind") == "door" and means.get("stolen_from"):
        owner = means["stolen_from"]
        noticed = False
        if cid == owner and means.get("key"):
            row = _one(conn, "MATCH (x:ItemNode {id: $i}) RETURN x.blob", {"i": means["key"]})
            noticed = bool(_detail(row[0] if row else "").get("noticed"))
        if via == "saw" or noticed:
            out.append(ddx.fill(ddx.DYN_CASE_DOOR_KEY, owner=nm(owner)))
    if means.get("kind") == "bite":
        out.append("The body was found bloodless, with twin marks at the throat.")
    return out


def case_block(conn, cid, now=None, omit_truth_case="", known_text=""):
    """The text of case_block_ex (see it)."""
    return case_block_ex(conn, cid, now=now, omit_truth_case=omit_truth_case,
                         known_text=known_text)[0]


def case_block_ex(conn, cid, now=None, omit_truth_case="", known_text="", pin_case=""):
    """-> (the dialogue prompt's MATTERS block for soul `cid` ('' when nothing touches him), the
    deed ids it rendered). The open cases (inquiry / accused / bound_over / tried) he may know of
    (see WHO LEARNS OF A CASE above), at most CASE_BLOCK_MAX, newest first - each with the truth
    line (omitted only for `omit_truth_case`'s accused, in the moot's own scene, whose directive
    gives it) and his OWN part of the deed's trail; DYN_CASE_CLOSED once. `known_text`: the
    known-deeds block already built (a hush it tells is not said twice). Fail-soft: ('', [])."""
    try:
        import dialogue_dynamic_ext as ddx
        from db import deeds
        rows = []
        res = conn.execute(
            "MATCH (k:CaseNode) WHERE k.state IN $st RETURN k.id, k.state, k.crime, k.accused_id, "
            "k.accuser_id, k.victim_id, k.minted_minute, coalesce(k.deed_id, ''), "
            "coalesce(k.detail, ''), coalesce(k.court, ''), coalesce(k.county_id, '') "
            "ORDER BY k.minted_minute DESC, k.id",
            {"st": list(CASE_BLOCK_STATES)})
        while res.has_next():
            r = res.get_next()
            rows.append({"id": r[0], "state": r[1], "crime": r[2] or "", "accused": r[3] or "",
                         "accuser": r[4] or "", "victim": r[5] or "", "minted": int(r[6] or 0),
                         "deed_id": r[7] or "", "det": _detail(r[8]), "court": r[9] or "",
                         "county": r[10] or ""})
        rows = [r for r in rows if r["deed_id"]]
        if not rows:
            return "", []
        word_cols = deeds.has_word_cols(conn)
        got = conn.execute(
            "MATCH (c:Character {id: $c})-[r:KNOWS_DEED]->(d:Deed) WHERE d.id IN $ids RETURN d.id, "
            "r.via" + (", coalesce(r.belief, ''), coalesce(r.hushed_by, ''), "
                       "coalesce(r.hush_how, '')" if word_cols else ""),
            {"c": cid, "ids": [r["deed_id"] for r in rows]})
        held = {}
        while got.has_next():
            g = got.get_next()
            held[g[0]] = {"via": g[1] or "", "belief": g[2] if word_cols else "",
                          "hush": (g[3], g[4]) if word_cols and g[3] else None}

        def visible(r):
            if r["accused"] == cid or r["accuser"] == cid:
                return True
            if cid in _inquiry_circle(r["det"]):         # reached by it, or asked by the lord (C5b)
                return True
            _cov = (r["det"] or {}).get("cover")              # cases C7a: one who made a pact on it knows of it
            if isinstance(_cov, list) and any(isinstance(e, dict) and e.get("by") == cid for e in _cov):
                return True
            if r["state"] in CASE_CHARGED_STATES:       # public: any holder who believes it
                h = held.get(r["deed_id"])
                return bool(h) and h["belief"] != "disbelieved"
            return False                                 # covert: only those it has reached

        mine = [r for r in rows if visible(r)]
        if pin_case:        # the matter the lord is asking about this turn rides ahead of the cap
            mine.sort(key=lambda r: r["id"] != pin_case)
        mine = mine[:CASE_BLOCK_MAX]
        if not mine:
            return "", []
        if now is None:
            now = deeds._now(conn)
        row = _one(conn, "MATCH (c:Character {id: $c}) RETURN c.roles, coalesce(c.council_of, '')",
                   {"c": cid})
        me = {"roles": list(row[0] or []) if row else [], "council_of": (row[1] if row else "") or ""}
        namer = deeds.viewer_namer(conn, cid)
        trails = {r["id"]: trail_of(conn, r["deed_id"]) for r in mine}
        pre = getattr(namer, "prefetch", None)
        if pre:
            ids = set()
            for r in mine:
                t = trails[r["id"]]
                ids |= {r["accused"], r["accuser"], str((t.get("means") or {}).get("stolen_from") or "")}
                ids |= set(t.get("present") or ()) | set((t.get("means") or {}).get("office_holders") or ())
                for e in (r.get("det") or {}).get("cover") or ():
                    if isinstance(e, dict):
                        ids |= {str(x) for x in (e.get("who") or ())} | {str(e.get("by") or "")}
            pre({i for i in ids if i})
        items, rendered = [], []
        for case in mine:
            h = held.get(case["deed_id"]) or {}
            try:
                items.extend(_case_lines(
                    conn, cid, case, trails[case["id"]], now, namer, me, via=h.get("via") or "",
                    hush=h.get("hush"),
                    omit_truth=bool(omit_truth_case) and case["id"] == omit_truth_case
                    and case["accused"] == cid, known_text=known_text))
                rendered.append(case["deed_id"])
            except Exception as exc:
                print(f"[case_trail] case {case['id']} lines skipped: {exc}")
        if not items:
            return "", []
        items.append(ddx.DYN_CASE_CLOSED)
        return (ddx.DYN_CASE_HEADER + "\n" + "\n".join(f"  - {ln}" for ln in items) + "\n\n",
                rendered)
    except Exception as exc:
        print(f"[case_trail] case block skipped: {exc}")
        return "", []
