"""
span_choice.py — Phase 2A of The Span: THE HOUSEHOLD'S CHOICE
(plans/the-span.md §3, plans/the-span-texts.md §A and §D).

Owns the household pursuit menu builder, the span choice prompt assembly
(sharing IDLE_BE_WHO_YOU_ARE and IDLE_BODY_AND_HEART with idle_engine),
the model decision call, the deterministic keyed fallback table, and the
single-flight ambient background runner. Never writes GameState.span_state.
"""
import datetime
import json
import os
import threading
import zlib

from db import ages
from db import contact_engine
from db import drama_engine as de
from db import idle_engine
from db import idle_render
from db import name_knowledge as nk
from db import when
from db.idle_engine import (
    FEED_CHOICE_TEXT,
    IDLE_ADULT_LICENCE,
    IDLE_BE_WHO_YOU_ARE,
    IDLE_BODY_AND_HEART,
    PHYSICIAN_CHOICE_TEXT,
)

# Make sure drama_engine exposes MAX_ACTIVE_THREADS alongside ACTIVE_THREAD_CAP.
if not hasattr(de, "MAX_ACTIVE_THREADS"):
    de.MAX_ACTIVE_THREADS = getattr(de, "ACTIVE_THREAD_CAP", 3)

# ---------------------------------------------------------------------------
# Authored prompt texts (plans/the-span-texts.md §A — character-for-character)
# ---------------------------------------------------------------------------

SPAN_WILL = (
    "You are the private will of one character in a grounded medieval life-simulation (1066). The user message is everything you know of yourself and this hour — your whole mind. The lord has let a span of days go by, and you will live through them. Decide what you will SET YOURSELF TO across those days: one real aim, not a mood. Reckon it briefly in 'reasoning', then answer."
)

SPAN_CHOICES = (
    "THESE DAYS. You are told under THESE DAYS how many days pass and from when. You live them as you always do — you eat at the board, sleep in your own bed and keep your post — and across them you set yourself to ONE thing beyond that round: the thing this person, as they are now, would truly reach for. Your wants, your loves and grudges, your fears and your station choose it; not what would please the lord, and not what would make a tale. A soul with nothing burning in them may simply rest, pray or keep to their own, and that is a true choice too.\n"
    "\n"
    "You choose only what you will TRY. Whether it comes to anything is settled by the days themselves — by your skill, by how the other regards you, and by chance — never by you. Do not say how it went, and do not promise yourself that it will go well.\n"
    "\n"
    "Your choices are listed at the end of the user message under YOUR CHOICES FOR THESE DAYS. Each says what it truly does, and some name the people it may be aimed at, each with an id in square brackets. Choose exactly one. If it names people, choose exactly one of them, by that id. A choice or a person not on your list is not yours."
)

SPAN_SCHEMA = (
    'Reply STRICT JSON: {"reasoning": "<one or two short sentences, in character: your private reckoning>", "pursuit": "<one choice id exactly as written under YOUR CHOICES FOR THESE DAYS>", "target": "<the id in square brackets of one person named under that choice, or null if it names none>", "aim": "<two short sentences to your future self, in your own voice and in whole sentences: what you mean to do with these days, and why it sits with you>"}'
)

SPAN_STATIC = (
    SPAN_WILL + "\n\n" + IDLE_BE_WHO_YOU_ARE + "\n\n" + IDLE_BODY_AND_HEART + "\n\n"
    + SPAN_CHOICES + "\n\n" + SPAN_SCHEMA
)

MENU_TEXTS = {
    "befriend": (
        "win the warmth of someone you know, or mend a quarrel with them — time spent with them, small kindnesses, a word at the right moment. It moves how they regard you, a little either way."
    ),
    "win_favour": (
        "seek the good opinion of someone above you or of use to you — service, being seen at their side, a gift where it would tell. It moves their regard of you; gifts cost you coin."
    ),
    "flirt": (
        "let someone you are drawn to see it — looks, company, small attentions, nothing promised. It may kindle their liking or cool it."
    ),
    "court": (
        "pursue a match with someone free to wed, openly, as courtship is done in this house."
    ),
    "undermine": (
        "turn others against someone you hold a grievance against — a doubt sown here, a story told there. If you are found out, the shame is yours."
    ),
    "train": (
        "give the days to arms — the yard, the blade, the horse. It may sharpen your hand; the body pays a little."
    ),
    "study": (
        "give the days to letters, reckoning or learning. It may sharpen your mind."
    ),
    "devotion": (
        "give the days to prayer and the church. It eases the strain and deepens your faith."
    ),
    "rest": (
        "keep to your own round, ask nothing more of the days, and let the strain ease."
    ),
    "work_trade": (
        "put your hand to your trade, accounts or labour — earn honest coin toward your aims and keep the county's works turning."
    ),
    "seek_advancement": (
        "press the lord for something you want of him — a post, a gift, his leave, a better place in his house. When the days are done your petition waits for him."
    ),
    "petition": (
        "put to the lord the matter your office has been pressing: {ask}. When the days are done it waits for his answer."
    ),
    # Opus's text (conversion V4b, C4); needs span_tables.PURSUITS['proselytise'] + NPC_PURSUITS (faith_spread.span_ready).
    "proselytise": (
        "give the days to spreading your faith — seek out one who keeps another and ask them to take yours. The answer is theirs."
    ),
    "scheme": (
        "set your scheme against {scheme_target} in motion — the plan you have been turning over. It runs on through the days, whether or not it prospers."
    ),
}

# Choices that name nobody by nature (kept even when people == []).
_NAMES_NOBODY = frozenset({
    "train", "study", "devotion", "rest", "work_trade", "seek_advancement", "petition",
})

_SOLDIER_ROLE_KEYS = frozenset({
    "marshal", "captain_of_guard", "guard", "household_knight", "squire",
    "man_at_arms",
})
_SOLDIER_TOKENS = (
    "marshal", "guard", "knight", "soldier", "squire", "man-at-arms",
    "man_at_arms", "captain", "sergeant", "warrior", "watchman",
)
_CLERK_STEWARD_ROLE_KEYS = frozenset({
    "steward", "chancellor", "chaplain", "physician", "tutor", "astrologer",
    "antiquarian", "seneschal", "advisor",
})
_CLERK_STEWARD_TOKENS = (
    "steward", "clerk", "scribe", "chancellor", "scholar", "tutor",
    "seneschal", "bailiff", "reeve", "antiquarian", "notary",
)


class _PersonTuple(tuple):
    """2-tuple `(cid, name)` that also supports dict-style `p['id']`/`p['cid']`/`p['name']`."""

    def __getitem__(self, key):
        if isinstance(key, str):
            if key in ("id", "cid"):
                return super().__getitem__(0)
            if key == "name":
                return super().__getitem__(1)
            raise KeyError(key)
        return super().__getitem__(key)

    def get(self, key, default=None):
        if key in ("id", "cid"):
            return super().__getitem__(0)
        if key == "name":
            return super().__getitem__(1)
        return default


def h01(key):
    """Keyed deterministic roll in [0.0, 1.0)."""
    return (zlib.crc32(str(key).encode("utf-8")) % 100_000) / 100_000.0


def _rows(conn, q, p=None):
    if conn is None:
        return []
    res = conn.execute(q, p or {})
    out = []
    while res.has_next():
        out.append(res.get_next())
    return out


def _one(conn, q, p=None):
    r = _rows(conn, q, p)
    return r[0] if r else None


def _span_id_of(span):
    if isinstance(span, dict):
        return str(span.get("id") or span.get("span_id") or "")
    if isinstance(span, str):
        return span
    return ""


def _span_days_of(span):
    if isinstance(span, dict):
        try:
            return max(1, int(span.get("days") or 1))
        except (TypeError, ValueError) as exc:
            print(f"[span] _span_days_of skipped: {exc}")
            return 1
    return 1


def _clock_date_and_min(conn, span=None):
    """Return (start_date, now_min) for the span."""
    d = None
    t = 840
    if isinstance(span, dict):
        if span.get("start_min") is not None:
            try:
                t = int(span["start_min"])
            except (TypeError, ValueError) as exc:
                print(f"[span] _clock_date_and_min start_min skipped: {exc}")
                t = 840
        if span.get("start_day") is not None:
            try:
                d = datetime.date.fromordinal(int(span["start_day"]))
            except Exception as exc:
                print(f"[span] _clock_date_and_min start_day skipped: {exc}")
                d = None
        elif span.get("start_date"):
            sd = span["start_date"]
            if isinstance(sd, datetime.datetime):
                d = sd.date()
            elif isinstance(sd, datetime.date):
                d = sd
            elif isinstance(sd, str):
                try:
                    d = datetime.date.fromisoformat(sd[:10])
                except Exception as exc:
                    print(f"[span] _clock_date_and_min start_date skipped: {exc}")
                    d = None
    if d is None and conn is not None:
        try:
            row = _one(conn, "MATCH (g:GameState) RETURN g.current_date, g.current_time")
            if row and row[0] is not None:
                d0 = row[0]
                d = d0.date() if hasattr(d0, "date") else d0
                if row[1] is not None and not (isinstance(span, dict) and span.get("start_min") is not None):
                    t = int(row[1])
        except Exception as exc:
            print(f"[span] _clock_date_and_min GameState skipped: {exc}")
    if d is None:
        d = datetime.date(1066, 9, 15)
    return d, d.toordinal() * 1440 + int(t)


def _player_id(conn):
    row = _one(conn, "MATCH (c:Character) WHERE 'Player' IN c.roles "
                     "RETURN c.id ORDER BY c.id LIMIT 1")
    return row[0] if row else None


def _find_lord_id(conn, lord_id=None):
    if lord_id:
        return lord_id
    return _player_id(conn)


def _find_fort_id(conn, cid, lord_id):
    try:
        from db import span_engine
        # _fort_here: the NPCs who pursue are the castle he stands in (user 11-05)
        fid = span_engine._fort_here(conn, lord_id)
        if fid:
            return fid
    except Exception as exc:
        print(f"[span] _find_fort_id _player_fort skipped: {exc}")
    for who in (cid, lord_id):
        if not who:
            continue
        try:
            from db import post_engine
            pl = post_engine.place_of_char(conn, who)
            if pl:
                return pl
        except Exception as exc:
            print(f"[span] _find_fort_id place_of_char skipped: {exc}")
    return None


def _role_key_of(roles):
    try:
        from db.household_generator import role_key_of
        return role_key_of(list(roles or []))
    except Exception as exc:
        print(f"[span] _role_key_of skipped: {exc}")
        return None


def _is_noble_char(is_noble_col, roles):
    if is_noble_col:
        return True
    rset = set(roles or ())
    return bool(rset & {"Ruler", "Consort", "Heir", "Player", "King", "Duke",
                        "Count", "Emperor", "Noble"})


def _kin_sets(conn, cid):
    """Return (all_kin_cids, blood_kin_cids) for `cid` across the graph."""
    all_kin = set()
    blood_kin = set()
    if conn is None or not cid:
        return all_kin, blood_kin
    try:
        from db import schema as _schema
        _schema.ensure_migrations(conn)
    except Exception as exc:
        print(f"[span] _kin_sets ensure_migrations skipped: {exc}")
    blood_queries = (
        "MATCH (a:Character {id: $id})-[:IS_CHILD_OF]->(b:Character) RETURN b.id ORDER BY b.id",
        "MATCH (b:Character)-[:IS_PARENT_OF]->(a:Character {id: $id}) RETURN b.id ORDER BY b.id",
        "MATCH (b:Character)-[:IS_CHILD_OF]->(a:Character {id: $id}) RETURN b.id ORDER BY b.id",
        "MATCH (a:Character {id: $id})-[:IS_PARENT_OF]->(b:Character) RETURN b.id ORDER BY b.id",
        "MATCH (a:Character {id: $id})-[:IS_CHILD_OF]->(p:Character)<-[:IS_CHILD_OF]-(b:Character) RETURN b.id ORDER BY b.id",
        "MATCH (p:Character)-[:IS_PARENT_OF]->(a:Character {id: $id}) MATCH (p)-[:IS_PARENT_OF]->(b:Character) RETURN b.id ORDER BY b.id",
    )
    for q in blood_queries:
        try:
            for (bid,) in _rows(conn, q, {"id": cid}):
                if bid and bid != cid:
                    blood_kin.add(bid)
                    all_kin.add(bid)
        except Exception as exc:
            print(f"[span] _kin_sets blood query skipped: {exc}")
            continue
    marital_queries = (
        "MATCH (a:Character {id: $id})-[:MARRIED_TO]-(b:Character) RETURN b.id ORDER BY b.id",
        "MATCH (a:Character {id: $id})-[:BETROTHED_TO]-(b:Character) RETURN b.id ORDER BY b.id",
        "MATCH (a:Character {id: $id})-[:CONCUBINE_OF]-(b:Character) RETURN b.id ORDER BY b.id",
    )
    for q in marital_queries:
        try:
            for (bid,) in _rows(conn, q, {"id": cid}):
                if bid and bid != cid:
                    all_kin.add(bid)
        except Exception as exc:
            print(f"[span] _kin_sets marital query skipped: {exc}")
            continue
    return all_kin, blood_kin


def _wed_or_betrothed_set(conn, cids):
    """Return the subset of `cids` that have a living MARRIED_TO or BETROTHED_TO partner."""
    ids = sorted({c for c in (cids or ()) if c})
    wed = set()
    if conn is None or not ids:
        return wed
    try:
        from db import schema as _schema
        _schema.ensure_migrations(conn)
    except Exception as exc:
        print(f"[span] _wed_or_betrothed_set ensure_migrations skipped: {exc}")
    for rel in ("MARRIED_TO", "BETROTHED_TO"):
        try:
            for a_id, b_id, b_dead in _rows(
                conn,
                f"MATCH (a:Character)-[:{rel}]-(b:Character) "
                "WHERE a.id IN $ids "
                "RETURN a.id, b.id, coalesce(b.is_dead, false) ORDER BY a.id, b.id",
                {"ids": ids},
            ):
                if a_id and b_id and not b_dead:
                    wed.add(a_id)
        except Exception as exc:
            print(f"[span] _wed_or_betrothed_set {rel} skipped: {exc}")
            continue
    return wed


def _met_set(conn, cid):
    """Characters `cid` has a HAS_MET edge with (undirected). Never mints HAS_MET."""
    out = set()
    if conn is None or not cid:
        return out
    try:
        from db import schema as _schema
        _schema.ensure_migrations(conn)
        for (bid,) in _rows(
            conn,
            "MATCH (a:Character {id: $a})-[:HAS_MET]-(b:Character) RETURN b.id ORDER BY b.id",
            {"a": cid},
        ):
            if bid and bid != cid:
                out.add(bid)
    except Exception as exc:
        print(f"[span] _met_set skipped: {exc}")
    return out


def _score_map(conn, cid, target_cids, rel_table):
    """Directed edge scores (cid)-[r:rel_table]->(t) for target_cids."""
    ids = sorted({c for c in (target_cids or ()) if c})
    out = {}
    if conn is None or not cid or not ids:
        return out
    try:
        for tid, sc in _rows(
            conn,
            f"MATCH (a:Character {{id: $a}})-[r:{rel_table}]->(b:Character) "
            "WHERE b.id IN $ids RETURN b.id, r.score ORDER BY b.id",
            {"a": cid, "ids": ids},
        ):
            if tid is not None and sc is not None:
                out[tid] = int(sc)
    except Exception as exc:
        print(f"[span] _score_map {rel_table} skipped: {exc}")
    return out


def _name_as_known(conn, viewer_cid, target_cid, target_info, *,
                   lord_id=None, named_ids=None, kin_ids=None):
    """Name of `target_cid` as `viewer_cid` knows it (idle_render's naming)."""
    raw_name = (target_info.get("name") or "").strip() or "someone"
    if target_cid == lord_id or "Player" in (target_info.get("roles") or ()):
        return raw_name
    if kin_ids and target_cid in kin_ids:
        return raw_name
    if target_info.get("is_placeholder"):
        return raw_name
    known = True if named_ids is None else (target_cid in named_ids)
    try:
        res = nk.perceived_npc(
            conn, viewer_cid, target_cid, raw_name,
            roles=target_info.get("roles"),
            gender=target_info.get("gender"),
            age=target_info.get("age"),
            known=known,
            fam_ids=kin_ids,
            is_noble=bool(target_info.get("is_noble")),
        )
        return (res.get("name") or raw_name).strip()
    except Exception as exc:
        print(f"[span] _name_as_known skipped: {exc}")
        return raw_name if known else "a stranger"


def _format_officer_ask(conn, goal):
    """Turn an officer_goals entry into its plain description `{ask}`."""
    if isinstance(goal, str):
        return goal.strip().rstrip(".")
    if not isinstance(goal, dict):
        return ""
    for k in ("ask", "text", "summary", "label", "description"):
        if goal.get(k) and isinstance(goal[k], str) and goal[k].strip():
            return goal[k].strip().rstrip(".")
    kind = str(goal.get("kind") or "").strip()
    args = goal.get("args") if isinstance(goal.get("args"), dict) else {}
    if kind == "start_work":
        key = str(args.get("key") or "").strip()
        work_name = key.replace("_", " ") if key else "a new work"
        try:
            from db import finance_works as fw
            if key in fw.WORKS and fw.WORKS[key].get("name"):
                work_name = fw.WORKS[key]["name"].lower()
        except Exception as exc:
            print(f"[span] _format_officer_ask finance_works skipped: {exc}")
        county_id = args.get("county_id")
        if county_id and conn is not None:
            row = _one(conn, "MATCH (l:LocationNode {id: $c}) RETURN l.name",
                       {"c": county_id})
            if row and row[0]:
                return f"beginning work on {work_name} in {row[0]}".rstrip(".")
        return f"beginning work on {work_name}".rstrip(".")
    if kind == "set_policy":
        if args.get("alms") == "open":
            return "opening the alms-chest to ease unrest"
        return "a change in the county's policy"
    if kind == "raise_retinue":
        return "raising more men for the retinue"
    if kind == "send_for_knight":
        return "sending for a knight to take the hall's service"
    if kind == "patrol_road":
        county_id = args.get("county_id")
        if county_id and conn is not None:
            row = _one(conn, "MATCH (l:LocationNode {id: $c}) RETURN l.name",
                       {"c": county_id})
            if row and row[0]:
                return f"sending a patrol onto the roads of {row[0]}".rstrip(".")
        return "sending a patrol onto the county roads"
    if kind:
        return kind.replace("_", " ").rstrip(".")
    return ""


def _officer_petition_ask(conn, cid, role_key, lord_id):
    """If `cid` is an officer with a standing ask in `finance_state.officer_goals[tid]`,
    return its plain description string; else None."""
    if conn is None or not cid:
        return None
    try:
        from db import finance_engine as fe
        fe.ensure_schema(conn)
        state = fe._load_state(conn)
    except Exception as exc:
        print(f"[span] _officer_petition_ask _load_state skipped: {exc}")
        return None
    if not isinstance(state, dict):
        return None
    og_all = state.get("officer_goals")
    if not isinstance(og_all, dict) or not og_all:
        return None

    # Determine which officer seat(s) `cid` holds.
    seats = set()
    if role_key in _council_seat_roles():
        seats.add(role_key)
    for seat in ("steward", "marshal", "chancellor", "spymaster", "chaplain"):
        seat_map = state.get(seat)
        if isinstance(seat_map, dict):
            for _tid, info in seat_map.items():
                if isinstance(info, dict) and info.get("cid") == cid:
                    seats.add(seat)

    # Order title_ids: lord's held titles first, then any remaining keys in officer_goals.
    tids = []
    if lord_id:
        for (tid,) in _rows(
            conn,
            "MATCH (c:Character {id: $p})-[:HOLDS_TITLE]->(t:TitleNode) "
            "RETURN t.id ORDER BY t.id",
            {"p": lord_id},
        ):
            if tid and tid not in tids:
                tids.append(tid)
    for tid in sorted(og_all.keys()):
        if tid not in tids:
            tids.append(tid)

    for tid in tids:
        entry = og_all.get(tid)
        if not entry:
            continue
        if isinstance(entry, dict):
            # Could be {cid_or_role: ask} or a single goal dict
            if cid in entry:
                ask = _format_officer_ask(conn, entry[cid])
                if ask:
                    return ask
            for seat in sorted(seats):
                if seat in entry:
                    ask = _format_officer_ask(conn, entry[seat])
                    if ask:
                        return ask
            if entry.get("cid") == cid or entry.get("officer_cid") == cid or (
                str(entry.get("officer") or entry.get("role") or "").lower() in seats
            ):
                ask = _format_officer_ask(conn, entry)
                if ask:
                    return ask
        elif isinstance(entry, list):
            for g in entry:
                if isinstance(g, dict):
                    g_cid = g.get("cid") or g.get("officer_cid")
                    g_role = str(g.get("officer") or g.get("role") or "").strip().lower()
                    if g_cid == cid or (g_role and g_role in seats):
                        ask = _format_officer_ask(conn, g)
                        if ask:
                            return ask
                elif isinstance(g, str) and seats:
                    ask = _format_officer_ask(conn, g)
                    if ask:
                        return ask
    return None


def _grievance_target_for(conn, cid, fort_id, now_min, known_ids, opinion_by_cid,
                          lord_id):
    """Find `cid`'s held grievance target cid (if any) for `scheme`, when the
    fort has fewer than `drama_engine.MAX_ACTIVE_THREADS` live threads."""
    if conn is None or not cid:
        return None
    max_threads = int(getattr(de, "MAX_ACTIVE_THREADS",
                              getattr(de, "ACTIVE_THREAD_CAP", 3)))
    active_threads = []
    if fort_id:
        try:
            de.ensure_schema(conn)
            active_threads = [
                t for t in (de._load_threads(conn, fort_id) or [])
                if isinstance(t, dict) and t.get("state") == "active"
            ]
        except Exception as exc:
            print(f"[span] _grievance_target_for _load_threads skipped: {exc}")
            active_threads = []
    if len(active_threads) >= max_threads:
        return None
    # If this soul is already running an active thread as subject, do not open a second.
    if any(t.get("subject_id") == cid for t in active_threads):
        return None

    # THE ADMIRATION SHIELD (esteem-flags): a soul `cid` ADMIRES is never the
    # grievance target, from ANY source below - each skips an admired
    # candidate and falls through to the next.
    admired = set()
    try:
        admired = {a for (a,) in _rows(
            conn,
            "MATCH (a:Character {id: $a})-[e:ESTEEM_OF]->(b:Character) "
            "WHERE coalesce(e.admires, false) = true "
            "RETURN b.id ORDER BY b.id LIMIT 40", {"a": cid})}
    except Exception:
        pass        # a world without the column: nobody is admired yet

    # 1. Recent drama_beat grievance in the fort (idle_engine._snapshot_context rule).
    if fort_id:
        try:
            de.ensure_schema(conn)
            week_ago = de.date_of_abs(now_min - 7 * 1440)
            for r in de._recent_events(conn, fort_id, week_ago):
                ev = de._row_to_ev(r)
                if (ev.get("type") == "drama_beat"
                        and ev.get("target_id") == cid
                        and ev.get("template_key") in (
                            "harsh_master", "meal_quarrel",
                            "petty_quarrel", "insult_beat")):
                    wronger = ev.get("subject_id")
                    if wronger and wronger in known_ids and wronger not in admired:
                        return wronger
        except Exception as exc:
            print(f"[span] _grievance_target_for _recent_events skipped: {exc}")

    # 2. IS_RIVAL edge (formal rivalry / grudge, including against the lord).
    try:
        from db import schema as _schema
        _schema.ensure_migrations(conn)
        for (rid,) in _rows(
            conn,
            "MATCH (a:Character {id: $a})-[:IS_RIVAL]-(b:Character) "
            "WHERE coalesce(b.is_dead, false) = false "
            "RETURN b.id ORDER BY b.id",
            {"a": cid},
        ):
            if rid and rid in known_ids and rid not in admired:
                return rid
    except Exception as exc:
        print(f"[span] _grievance_target_for IS_RIVAL skipped: {exc}")

    # 3. A recorded Deed where `cid` was wronged by someone known.
    try:
        from db import deeds as _deeds
        _deeds.ensure_schema(conn)
        for (actor_id,) in _rows(
            conn,
            "MATCH (v:Character {id: $a})-[r1:INVOLVED_IN]->(d:Deed)"
            "<-[r2:INVOLVED_IN]-(actor:Character) "
            "WHERE r1.role = 'victim' AND r2.role = 'actor' "
            "AND coalesce(actor.is_dead, false) = false "
            "RETURN actor.id ORDER BY d.minute DESC, d.id DESC, actor.id",
            {"a": cid},
        ):
            if actor_id and actor_id in known_ids and actor_id not in admired:
                return actor_id
    except Exception as exc:
        print(f"[span] _grievance_target_for deeds skipped: {exc}")

    # 4. Grievance against the lord (opinion <= -30 is undermine for mortals,
    #    "never the lord: that is a scheme" — plans/the-span-texts.md §D).
    if lord_id and lord_id in known_ids and lord_id not in admired \
            and int(opinion_by_cid.get(lord_id, 0)) <= -30:
        return lord_id

    # 5. BITTER ENVY (esteem-flags): `cid` envies someone (ESTEEM_OF reproach:
    #    HIGH esteem, hostile heart) and holds a bitter trait. The lord is a
    #    normal target here (as in 4); anyone else must be a known, live soul.
    try:
        from db import generator as _gen
        _vt = _one(conn, "MATCH (c:Character {id: $id}) "
                         "RETURN coalesce(c.visible_traits, [])", {"id": cid})
        if _vt and set(_vt[0] or ()) & set(_gen._ESTEEM_BITTER):
            for (bid,) in _rows(
                conn,
                "MATCH (a:Character {id: $a})-[e:ESTEEM_OF]->(b:Character) "
                "WHERE coalesce(e.reproach, false) = true "
                "AND coalesce(e.admires, false) = false "
                "AND coalesce(b.is_dead, false) = false "
                "RETURN b.id ORDER BY e.score DESC, b.id LIMIT 8",
                {"a": cid},
            ):
                if bid and bid != cid and bid in known_ids and bid not in admired:
                    return bid
    except Exception as exc:
        print(f"[span] _grievance_target_for envy skipped: {exc}")

    return None


def _council_seat_roles():
    """The council's five seats as role keys (officer_missions.SEATS — the
    same tuple council_engine keeps)."""
    from db import officer_missions
    return set(officer_missions.SEATS)


def menu_for(conn, cid, span=None, *, league_cids=None, lord_id=None):
    """Build the ordered pursuit menu for `cid` according to plans/the-span-texts.md §D.

    Returns a list of `{"id": str, "text": str, "people": [(target_cid, name_as_known)]}`.
    """
    if conn is not None:
        try:
            from db import schema as _schema
            _schema.ensure_migrations(conn)
        except Exception as exc:
            print(f"[span] menu_for ensure_migrations skipped: {exc}")
    lord_id = _find_lord_id(conn, lord_id)
    fort_id = _find_fort_id(conn, cid, lord_id)
    today, now_min = _clock_date_and_min(conn, span)

    roster = de._load_roster(conn, fort_id) if (conn is not None and fort_id) else []
    roster_by_cid = {m["cid"]: m for m in roster if m.get("cid")}

    # Away / travelling souls cannot be aimed at.
    away_cids = set()
    if conn is not None and fort_id:
        try:
            for a in idle_engine.travelling_roster(conn, fort_id) or []:
                if a.get("cid"):
                    away_cids.add(a["cid"])
        except Exception as exc:
            print(f"[span] menu_for travelling_roster skipped: {exc}")
    try:
        away_cids |= set(idle_engine._journey_riders() or ())
    except Exception as exc:
        print(f"[span] menu_for _journey_riders skipped: {exc}")
    if conn is not None and lord_id:
        try:
            from db import span_engine
            if span_engine._on_road_journey(conn, lord_id):
                away_cids.add(lord_id)
        except Exception as exc:
            print(f"[span] menu_for _on_road_journey skipped: {exc}")

    # Candidate IDs in the household/keep + league + lord.
    cand_ids = set(roster_by_cid.keys())
    for lcid in (league_cids or ()):
        if lcid:
            cand_ids.add(lcid)
    if lord_id:
        cand_ids.add(lord_id)
    cand_ids.add(cid)

    # Batch-read character facts for cid and all candidates.
    char_info = {}
    if conn is not None and cand_ids:
        for r in _rows(
            conn,
            "MATCH (c:Character) WHERE c.id IN $ids "
            "RETURN c.id, c.name, c.roles, c.gender, c.dob, "
            "coalesce(c.is_noble, false), coalesce(c.is_dead, false), "
            "coalesce(c.is_placeholder, false), "
            "coalesce(c.council_of, ''), coalesce(c.serves_cid, ''), "
            "coalesce(c.visible_traits, []), coalesce(c.hidden_traits, []) ORDER BY c.id",
            {"ids": sorted(cand_ids)},
        ):
            (c_id, c_name, c_roles, c_gender, c_dob, c_noble, c_dead,
             c_ph, c_council, c_serves, c_vis, c_hid) = r
            roles_list = list(c_roles or [])
            r_m = roster_by_cid.get(c_id) or {}
            rk = r_m.get("role_key") or _role_key_of(roles_list)
            true_age = None
            if c_dob is not None:
                try:
                    d_dob = c_dob.date() if hasattr(c_dob, "date") else c_dob
                    true_age = (today.year - d_dob.year
                                - ((today.month, today.day) < (d_dob.month, d_dob.day)))
                except Exception as exc:
                    print(f"[span] menu_for dob parse skipped: {exc}")
                    true_age = None
            char_info[c_id] = {
                "cid": c_id,
                "name": (c_name or r_m.get("name") or "").strip(),
                "roles": roles_list,
                "role_key": rk,
                "gender": c_gender or r_m.get("gender") or "",
                "dob": c_dob,
                "true_age": true_age,
                "age": true_age if true_age is not None else r_m.get("age"),
                "is_noble": _is_noble_char(c_noble, roles_list),
                "is_dead": bool(c_dead),
                "is_placeholder": bool(c_ph),
                "council_of": c_council or "",
                "serves_cid": c_serves or "",
                "visible_traits": list(c_vis or []),
                "hidden_traits": list(c_hid or []),
            }

    me_info = char_info.get(cid) or {
        "cid": cid, "name": "", "roles": [], "role_key": None,
        "gender": "", "dob": None, "true_age": None, "age": None,
        "is_noble": False, "is_dead": False, "is_placeholder": False,
        "council_of": "", "serves_cid": "",
        "visible_traits": [], "hidden_traits": [],
    }
    my_role_key = me_info.get("role_key")
    my_is_minor = (me_info.get("true_age") is None or ages.is_romance_minor(me_info.get("true_age")))

    # Who `cid` KNOWS: HAS_MET or kin or council, alive and not away.
    met_ids = _met_set(conn, cid)
    all_kin_ids, blood_kin_ids = _kin_sets(conn, cid)
    council_ids = set()
    if my_role_key in _council_seat_roles():
        if lord_id:
            council_ids.add(lord_id)
        for tid, tinfo in char_info.items():
            if tid != cid and tinfo.get("role_key") in _council_seat_roles():
                council_ids.add(tid)

    raw_known = (met_ids | all_kin_ids | council_ids) - {cid}
    known_ids = sorted(
        tid for tid in raw_known
        if tid in char_info
        and not char_info[tid]["is_dead"]
        and tid not in away_cids
    )

    # Naming as `cid` knows each person.
    try:
        named_ids = nk.named_set(conn, cid) if conn is not None else None
    except Exception as exc:
        print(f"[span] menu_for named_set skipped: {exc}")
        named_ids = None
    known_names = {
        tid: _name_as_known(
            conn, cid, tid, char_info[tid],
            lord_id=lord_id, named_ids=named_ids, kin_ids=all_kin_ids,
        )
        for tid in known_ids
    }

    # Scores: OPINION_OF and ATTRACTION_TO from `cid` to known_ids.
    opinion_by_cid = _score_map(conn, cid, known_ids, "OPINION_OF")
    attraction_by_cid = _score_map(conn, cid, known_ids, "ATTRACTION_TO")

    # Minor / romance_barred fence (both ways).
    barred_romance = set()
    if my_is_minor:
        barred_romance = set(known_ids)
    elif known_ids:
        try:
            barred_romance |= set(
                contact_engine.romance_barred_with(conn, cid, known_ids)
            )
        except Exception as exc:
            print(f"[span] menu_for romance_barred_with skipped: {exc}")
            barred_romance = set(known_ids)
        for tid in known_ids:
            if tid in barred_romance:
                continue
            if (char_info[tid].get("true_age") is None or ages.is_romance_minor(char_info[tid].get("true_age"))):
                barred_romance.add(tid)
                continue
            try:
                if (contact_engine.romance_barred(conn, cid, tid)
                        or contact_engine.romance_barred(conn, tid, cid)):
                    barred_romance.add(tid)
            except Exception as exc:
                print(f"[span] menu_for romance_barred skipped: {exc}")
                barred_romance.add(tid)

    # Wed / betrothed check for `court` (only between two unwed adults).
    wed_ids = _wed_or_betrothed_set(conn, [cid] + known_ids)

    # 1. befriend: up to 6 known people, lowest-opinion first (mending) then warmest.
    mending = sorted(
        [tid for tid in known_ids if int(opinion_by_cid.get(tid, 0)) < 0],
        key=lambda tid: (int(opinion_by_cid.get(tid, 0)), tid),
    )
    warmest = sorted(
        [tid for tid in known_ids if int(opinion_by_cid.get(tid, 0)) >= 0],
        key=lambda tid: (-int(opinion_by_cid.get(tid, 0)), tid),
    )
    befriend_ids = (mending + warmest)[:6]
    befriend_people = [_PersonTuple((tid, known_names[tid])) for tid in befriend_ids]

    # Active grievance & rival targets (used to block win_favour and feed scheme).
    grievance_cid = _grievance_target_for(
        conn, cid, fort_id, now_min, set(known_ids), opinion_by_cid, lord_id
    )
    rival_ids = set()
    try:
        for (rid,) in _rows(
            conn,
            "MATCH (a:Character {id: $a})-[:IS_RIVAL]-(b:Character) "
            "WHERE coalesce(b.is_dead, false) = false "
            "RETURN b.id ORDER BY b.id",
            {"a": cid},
        ):
            if rid:
                rival_ids.add(str(rid))
    except Exception as exc:
        print(f"[span] menu_for IS_RIVAL skipped: {exc}")

    # 2. win_favour: the lord, councillors, and anyone noble the soul knows (up to 6),
    #    excluding anyone the soul hates (opinion <= -25), rivals, or grudge targets.
    win_favour_cands = [
        tid for tid in known_ids
        if (
            tid == lord_id
            or char_info[tid].get("role_key") in _council_seat_roles()
            or char_info[tid].get("is_noble")
        )
        and int(opinion_by_cid.get(tid, 0)) > -25
        and tid not in rival_ids
        and tid != grievance_cid
    ]
    win_favour_cands.sort(
        key=lambda tid: (
            0 if tid == lord_id else (
                1 if char_info[tid].get("role_key") in _council_seat_roles() else 2
            ),
            -int(opinion_by_cid.get(tid, 0)),
            tid,
        )
    )
    win_favour_people = [_PersonTuple((tid, known_names[tid])) for tid in win_favour_cands[:6]]

    # 3. flirt: non-kin adults at attraction >= 20; adult blood kin (never minors)
    #    at attraction > 60 normally, or >= 20 when actor is Lustful or Deviant.
    _my_traits = {
        str(t or "").split("(", 1)[0].strip().lower()
        for t in (list(me_info.get("visible_traits") or ())
                  + list(me_info.get("hidden_traits") or ()))
        if t
    }
    _kin_flirt_relaxed = bool(_my_traits & {"lustful", "deviant"})
    flirt_cands = []
    if not my_is_minor:
        for tid in known_ids:
            if tid in barred_romance:
                continue
            if (char_info[tid].get("true_age") is None or ages.is_romance_minor(char_info[tid].get("true_age"))):
                continue
            _att_f = int(attraction_by_cid.get(tid, 0))
            if tid in blood_kin_ids:
                if (_att_f >= 20) if _kin_flirt_relaxed else (_att_f > 60):
                    flirt_cands.append(tid)
            elif _att_f >= 20:
                flirt_cands.append(tid)
        flirt_cands.sort(
            key=lambda tid: (
                -int(attraction_by_cid.get(tid, 0)),
                -int(opinion_by_cid.get(tid, 0)),
                tid,
            )
        )
    flirt_people = [_PersonTuple((tid, known_names[tid])) for tid in flirt_cands[:6]]

    # 4. court: only between two unwed adults (no MARRIED_TO, no BETROTHED_TO),
    #    NPC -> NPC (never the lord), never a minor, not romance_barred either way.
    court_cands = []
    if not my_is_minor and cid not in wed_ids:
        for tid in known_ids:
            if tid == lord_id or "Player" in (char_info[tid].get("roles") or ()):
                continue
            if tid in barred_romance or tid in blood_kin_ids or tid in wed_ids:
                continue
            if (char_info[tid].get("true_age") is None or ages.is_romance_minor(char_info[tid].get("true_age"))):
                continue
            court_cands.append(tid)
        court_cands.sort(
            key=lambda tid: (
                -int(attraction_by_cid.get(tid, 0)),
                -int(opinion_by_cid.get(tid, 0)),
                tid,
            )
        )
    court_people = [_PersonTuple((tid, known_names[tid])) for tid in court_cands[:6]]

    # 5. undermine: people the soul's opinion of is <= -30 (including the lord,
    #    so hostile household souls can sow tales against them during a Span).
    undermine_cands = [
        tid for tid in known_ids
        if int(opinion_by_cid.get(tid, 0)) <= -30
    ]
    undermine_cands.sort(key=lambda tid: (int(opinion_by_cid.get(tid, 0)), tid))
    undermine_people = [_PersonTuple((tid, known_names[tid])) for tid in undermine_cands[:6]]

    # 6. petition: only an officer whose finance_state.officer_goals[tid] holds an ask.
    petition_ask = _officer_petition_ask(conn, cid, my_role_key, lord_id)

    # 7. scheme: only with a held grievance target and < MAX_ACTIVE_THREADS live threads.
    scheme_people = (
        [_PersonTuple((grievance_cid, known_names[grievance_cid]))]
        if grievance_cid and grievance_cid in known_names
        else []
    )

    # Assemble menu in order; drop any people-targeting choice whose people list is empty.
    raw_items = []
    if petition_ask:
        raw_items.append({
            "id": "petition",
            "text": MENU_TEXTS["petition"].format(ask=petition_ask),
            "people": [],
        })
    raw_items.extend([
        {"id": "befriend", "text": MENU_TEXTS["befriend"], "people": befriend_people},
        {"id": "win_favour", "text": MENU_TEXTS["win_favour"], "people": win_favour_people},
        {"id": "flirt", "text": MENU_TEXTS["flirt"], "people": flirt_people},
        {"id": "court", "text": MENU_TEXTS["court"], "people": court_people},
        {"id": "undermine", "text": MENU_TEXTS["undermine"], "people": undermine_people},
        {"id": "train", "text": MENU_TEXTS["train"], "people": []},
        {"id": "study", "text": MENU_TEXTS["study"], "people": []},
        {"id": "devotion", "text": MENU_TEXTS["devotion"], "people": []},
        {"id": "rest", "text": MENU_TEXTS["rest"], "people": []},
        {"id": "work_trade", "text": MENU_TEXTS["work_trade"], "people": []},
    ])
    # bf1104c W4: a soul already of the lord's household (council seat, household post, service)
    # does not ask for "a place in your household" (report 173629: the court chaplain did).
    _of_household = False
    try:
        from db import petitions as _petitions
        _of_household = bool(conn is not None and _petitions._already_of_household(
            conn, lord_id, cid, me_info.get("roles"), me_info.get("council_of"),
            me_info.get("serves_cid")))
    except Exception as exc:
        print(f"[span] menu_for household read skipped: {exc}")
    if not _of_household:
        raw_items.append({"id": "seek_advancement", "text": MENU_TEXTS["seek_advancement"],
                          "people": []})
    if scheme_people:
        scheme_target_name = scheme_people[0][1]
        raw_items.append({
            "id": "scheme",
            "text": MENU_TEXTS["scheme"].format(scheme_target=scheme_target_name),
            "people": scheme_people,
        })

    # 8. proselytise (CONVERSION V4b): a Zealous soul, or clergy of a proselytizing faith, among those of another
    #    faith he knows; weight = his faith's fervor over 50. A no-op until Opus adds the span_tables entry.
    try:
        from db import faith_spread
        pre_ids, pre_w = faith_spread.span_targets(conn, cid, known_ids)
    except Exception as exc:
        print(f"[span] menu_for proselytise skipped: {exc}")
        pre_ids, pre_w = [], 0.0
    if pre_ids:
        raw_items.append({
            "id": "proselytise",
            "text": MENU_TEXTS["proselytise"],
            "people": [_PersonTuple((tid, known_names[tid])) for tid in pre_ids if tid in known_names],
            "weight": pre_w,
        })

    menu = []
    for item in raw_items:
        if item["id"] == "rest" or item["id"] in _NAMES_NOBODY or item["people"]:
            menu.append(item)
    if not any(m["id"] == "rest" for m in menu):
        menu.append({"id": "rest", "text": MENU_TEXTS["rest"], "people": []})
    return menu


def _snapshot_for_soul(conn, cid, span=None, *, lord_id=None):
    """Build `ctx` via `idle_engine._snapshot_context` for `cid`."""
    if conn is None or not cid:
        return {"cid": cid, "name": "someone", "age": None}
    lord_id = _find_lord_id(conn, lord_id)
    fort_id = _find_fort_id(conn, cid, lord_id)
    _today, now_min = _clock_date_and_min(conn, span)
    roster = de._load_roster(conn, fort_id) if fort_id else []
    member = next((m for m in roster if m.get("cid") == cid), None)
    if member is None:
        row = _one(
            conn,
            "MATCH (c:Character {id: $id}) "
            "RETURN c.name, c.roles, c.gender, c.dob, "
            "coalesce(c.visible_traits, []), coalesce(c.hidden_traits, []), "
            "coalesce(c.is_placeholder, false)",
            {"id": cid},
        )
        roles = list((row[1] if row else None) or [])
        traits = set((row[4] if row else None) or []) | set((row[5] if row else None) or [])
        member = {
            "cid": cid,
            "name": (row[0] if row and row[0] else "someone"),
            "roles": roles,
            "role_key": _role_key_of(roles),
            "rank": "low",
            "gender": (row[2] if row and row[2] else ""),
            "dob": row[3] if row else None,
            "traits": traits,
            "is_placeholder": bool(row[6]) if row else False,
            "age": 30,
            "bed": None,
        }
        if roster is not None:
            roster = list(roster) + [member]
    try:
        from db import span_engine
        locations = dict(span_engine._locations(conn) or {})
    except Exception as exc:
        print(f"[span] _snapshot_for_soul _locations skipped: {exc}")
        locations = {}
    if cid not in locations:
        r_loc = _one(
            conn,
            "MATCH (c:Character {id: $c})-[:LOCATED_IN]->(l:LocationNode) "
            "RETURN l.id ORDER BY l.id LIMIT 1",
            {"c": cid},
        )
        if r_loc and r_loc[0]:
            locations[cid] = r_loc[0]
    if lord_id and lord_id not in locations:
        p_loc = _one(
            conn,
            "MATCH (c:Character {id: $c})-[:LOCATED_IN]->(l:LocationNode) "
            "RETURN l.id ORDER BY l.id LIMIT 1",
            {"c": lord_id},
        )
        if p_loc and p_loc[0]:
            locations[lord_id] = p_loc[0]
    return idle_engine._snapshot_context(
        conn, fort_id, member, roster, locations, lord_id, now_min
    )


def _span_dates_str(conn, span):
    """Return (days, date_from_str, date_to_str) for THESE DAYS."""
    days = _span_days_of(span)
    if isinstance(span, dict) and span.get("date_from") and span.get("date_to"):
        return days, str(span["date_from"]), str(span["date_to"])
    d0, _now_min = _clock_date_and_min(conn, span)
    d1 = d0 + datetime.timedelta(days=days)
    date_from = when.day_words(d0) or d0.isoformat()
    date_to = when.day_words(d1) or d1.isoformat()
    return days, date_from, date_to


def build_messages(conn, cid, span, menu, ctx):
    """Assemble `(system, user)` for one soul's span choice.

    - `system` is `SPAN_STATIC` (byte-identical for every soul and every span).
    - `user` is `idle_render.render(ctx, ..., span=True)` (which omits
      `WHERE YOUR FEET CAN TAKE YOU` and `FURTHER CHOICES FOR YOU:` while
      keeping `IDLE_ADULT_LICENCE` gated on true age) followed by `THESE DAYS`
      and `YOUR CHOICES FOR THESE DAYS:`.
    """
    if ctx is None:
        ctx = _snapshot_for_soul(conn, cid, span)
    if menu is None:
        menu = menu_for(conn, cid, span)

    _purposes_val = None
    if ctx.get("your_purposes"):
        if (isinstance(ctx["your_purposes"], list)
                and ctx["your_purposes"]
                and isinstance(ctx["your_purposes"][0], dict)):
            try:
                from db.goals import GOAL_HEADER, render_goal_lines
                _purposes_val = [GOAL_HEADER] + render_goal_lines(ctx["your_purposes"])
            except Exception as _pex:
                print(f"[span] build_messages render_goal_lines skipped: {_pex}")
        else:
            _purposes_val = ctx["your_purposes"]

    _ctx_r = dict(ctx)
    _ctx_r["purposes_rendered"] = (
        _purposes_val if isinstance(_purposes_val, list)
        else ([_purposes_val] if _purposes_val else None)
    )
    _ctx_r["last_talk_rendered"] = idle_engine._render_last_parley(
        ctx.get("just_came_from_a_talk")
    )
    _phys = (ctx.get("physician") or {}).get("name")
    base_user = idle_render.render(
        _ctx_r,
        licence_text=IDLE_ADULT_LICENCE,
        feed_text=(FEED_CHOICE_TEXT if ctx.get("is_vampire") else ""),
        physician_text=(PHYSICIAN_CHOICE_TEXT.format(name=_phys) if _phys else ""),
        span=True,
    )

    days, date_from, date_to = _span_dates_str(conn, span)
    these_days_block = (
        f"THESE DAYS\n"
        f"The lord lets {days} days pass, from {date_from} to {date_to}."
    )
    if ctx.get("is_vampire"):
        these_days_block += (
            " By night you will quietly hunt to keep your thirst at bay as usual."
        )

    choice_lines = []
    for item in menu:
        cid_key = item["id"]
        text = item["text"]
        people = item.get("people") or []
        people_suffix = (
            " People: " + ", ".join(f"{name} [{p_cid}]" for p_cid, name in people)
            if people else ""
        )
        choice_lines.append(f"- {cid_key}: {text}{people_suffix}")

    choices_block = "YOUR CHOICES FOR THESE DAYS:\n" + "\n".join(choice_lines)
    user = "\n\n".join(
        part for part in (base_user, these_days_block, choices_block) if part
    )
    return SPAN_STATIC, user


# Cached per-soul trait/role metadata so fallback_pick works even if conn is None.
_SOUL_META = {}


def _soul_traits_and_roles(conn, cid):
    if conn is not None and cid:
        row = _one(
            conn,
            "MATCH (c:Character {id: $id}) "
            "RETURN coalesce(c.visible_traits, []), "
            "coalesce(c.hidden_traits, []), c.roles",
            {"id": cid},
        )
        if row:
            traits_low = {
                str(t).strip().lower()
                for t in list(row[0] or []) + list(row[1] or [])
                if t
            }
            roles = [str(r).strip() for r in (row[2] or []) if r]
            rk = _role_key_of(roles)
            low_roles = " ".join(r.lower() for r in roles)
            is_soldier = bool(
                (rk and rk in _SOLDIER_ROLE_KEYS)
                or any(tok in low_roles for tok in _SOLDIER_TOKENS)
            )
            is_clerk = bool(
                (rk and rk in _CLERK_STEWARD_ROLE_KEYS)
                or any(tok in low_roles for tok in _CLERK_STEWARD_TOKENS)
            )
            meta = (traits_low, is_soldier, is_clerk)
            _SOUL_META[cid] = meta
            return meta
    return _SOUL_META.get(cid) or (set(), False, False)


def fallback_pick(conn, cid, span, menu):
    """Keyed weighted fallback table (plans/the-span-texts.md §D).

    Die: `h01(f"span|{span_id}|{cid}|pick")`.
    """
    if menu is None and conn is not None:
        menu = menu_for(conn, cid, span)
    menu = list(menu or [])
    span_id = _span_id_of(span)
    die = h01(f"span|{span_id}|{cid}|pick")
    traits_low, is_soldier, is_clerk = _soul_traits_and_roles(conn, cid)

    weighted = []
    for item in menu:
        iid = item.get("id")
        people = item.get("people") or []
        w = 0.0
        if iid == "rest":
            w = 1.0
        elif iid == "befriend" and people:
            w = 1.0 + (1.0 if "gregarious" in traits_low else 0.0)
        elif iid == "win_favour" and people:
            w = 0.5 + (1.5 if "ambitious" in traits_low else 0.0)
        elif iid == "flirt" and people:
            w = 0.0 + (1.5 if "lustful" in traits_low else 0.0)
        elif iid == "undermine" and people:
            w = 0.4 + (
                1.5 if ("deceitful" in traits_low or "vengeful" in traits_low)
                else 0.0
            )
        elif iid == "devotion":
            w = 0.3 + (1.5 if "zealous" in traits_low else 0.0)
        elif iid == "proselytise" and people:
            w = (0.3 + (1.2 if "zealous" in traits_low else 0.0)) * float(item.get("weight") or 1.0)
        elif iid == "train":
            w = 0.3 + (1.0 if is_soldier else 0.0)
        elif iid == "study":
            w = 0.3 + (1.0 if is_clerk else 0.0)
        elif iid == "work_trade":
            w = 0.4 + (1.2 if ("diligent" in traits_low or "greedy" in traits_low) else 0.0)
        elif iid == "petition":
            w = 1.5
        if w > 0.0:
            weighted.append((item, w))

    total = sum(w for _item, w in weighted)
    if total <= 0.0:
        return {"pursuit": "rest", "target": None, "aim": "", "source": "table"}

    threshold = die * total
    acc = 0.0
    chosen = weighted[-1][0]
    for item, w in weighted:
        acc += w
        if threshold < acc:
            chosen = item
            break

    people = chosen.get("people") or []
    target = people[0][0] if people else None
    return {
        "pursuit": chosen["id"],
        "target": target,
        "aim": "",
        "source": "table",
    }


def _clean_target_id(raw_target):
    if raw_target is None:
        return None
    s = str(raw_target).strip()
    if s.startswith("[") and s.endswith("]"):
        s = s[1:-1].strip()
    if s.lower() in ("", "null", "none"):
        return None
    return s


def _decide_prepared(client, cid, span_meta, menu, messages):
    """Run only the model HTTP call (or pure fallback_pick) for `cid` using
    prebuilt `(system, user)` messages and `menu`. Never touches Kuzu `conn`.
    """
    if client is None or os.environ.get("SOVEREIGN_NO_LLM") == "1" or not messages:
        return fallback_pick(None, cid, span_meta, menu)

    try:
        system, user = messages
        response = client.chat.completions.create(
            model="default",
            messages=[
                {"role": "system", "content": system},
                {"role": "user", "content": user},
            ],
            response_format={"type": "json_object"},
            temperature=0.8,
            max_tokens=400,   # 260 truncated the JSON live (reasoning + aim), 10-15
            timeout=40.0,
            extra_body={"thinking_budget_tokens": 0},
        )
        msg = response.choices[0].message
        content = (
            getattr(msg, "content", None)
            or getattr(msg, "reasoning_content", None)
            or ""
        )
        from llm_util import extract_json_block
        block = extract_json_block(content or "{}")
        data = block if isinstance(block, dict) else json.loads(block or "{}")
        if not isinstance(data, dict):
            return fallback_pick(None, cid, span_meta, menu)

        pursuit = str(data.get("pursuit") or "").strip()
        by_id = {m["id"]: m for m in (menu or []) if isinstance(m, dict) and m.get("id")}
        if pursuit not in by_id:
            return fallback_pick(None, cid, span_meta, menu)

        choice = by_id[pursuit]
        people = choice.get("people") or []
        allowed_ids = [p[0] for p in people if isinstance(p, (list, tuple)) and len(p) >= 1]
        t_id = _clean_target_id(data.get("target"))

        if allowed_ids:
            if t_id is None and pursuit == "scheme" and len(allowed_ids) == 1:
                t_id = allowed_ids[0]
            if t_id not in allowed_ids:
                return fallback_pick(None, cid, span_meta, menu)
            target = t_id
        else:
            if t_id is not None:
                return fallback_pick(None, cid, span_meta, menu)
            target = None

        aim = (
            idle_engine._clean_note(data.get("aim"))
            or str(data.get("aim") or "").strip()
        )
        return {
            "pursuit": pursuit,
            "target": target,
            "aim": aim,
            "source": "model",
        }
    except Exception as exc:
        print(f"[span] decide skipped for {cid}: {exc}")
        return fallback_pick(None, cid, span_meta, menu)


def decide(client, conn, cid, span, menu, ctx):
    """Run the span choice model call for `cid`, or fall back to `fallback_pick`.

    Returns `{"pursuit": str, "target": str|None, "aim": str, "source": str}`.
    When called directly with a live `conn` on the request thread, writes `aim` via
    `idle_engine._write_plan_note(conn, cid, aim, now_min, kind="aim")`.
    """
    if menu is None and conn is not None:
        menu = menu_for(conn, cid, span)
    if ctx is None and conn is not None:
        ctx = _snapshot_for_soul(conn, cid, span)

    # Cache traits/roles while `ctx` or `conn` is in hand.
    if conn is not None:
        _soul_traits_and_roles(conn, cid)
    elif isinstance(ctx, dict) and cid not in _SOUL_META:
        t_low = {str(t).strip().lower() for t in (ctx.get("trait_names") or []) if t}
        rk = str(ctx.get("role") or "").strip().lower()
        _SOUL_META[cid] = (
            t_low,
            rk in _SOLDIER_ROLE_KEYS or any(k in rk for k in _SOLDIER_TOKENS),
            rk in _CLERK_STEWARD_ROLE_KEYS or any(k in rk for k in _CLERK_STEWARD_TOKENS),
        )

    if client is None or os.environ.get("SOVEREIGN_NO_LLM") == "1":
        return fallback_pick(None, cid, span, menu)

    try:
        messages = build_messages(conn, cid, span, menu, ctx)
    except Exception as exc:
        print(f"[span] decide build_messages skipped for {cid}: {exc}")
        return fallback_pick(None, cid, span, menu)

    pick = _decide_prepared(client, cid, span, menu, messages)
    if conn is not None and pick.get("source") == "model" and pick.get("aim"):
        now_min = (
            int(ctx["now_min"])
            if isinstance(ctx, dict) and ctx.get("now_min") is not None
            else _clock_date_and_min(conn, span)[1]
        )
        try:
            idle_engine._write_plan_note(conn, cid, pick["aim"], now_min, kind="aim")
        except Exception as exc:
            print(f"[span] decide _write_plan_note skipped for {cid}: {exc}")
    return pick


# ---------------------------------------------------------------------------
# Process-local span choice store & single-flight background queue
# ---------------------------------------------------------------------------

_LOCK = threading.Lock()
_RESULTS = {}   # span_id -> {cid: {pursuit, target, aim, source}}
_PENDING = {}   # span_id -> [cid, ...]
_EVENTS = {}    # span_id -> threading.Event


def results(span_id):
    """Return a copy of the decisions finished so far for `span_id`."""
    sid = _span_id_of(span_id)
    with _LOCK:
        return dict(_RESULTS.get(sid) or {})


def pending(span_id):
    """Return the list of `cid`s still undecided for `span_id`."""
    sid = _span_id_of(span_id)
    with _LOCK:
        return list(_PENDING.get(sid) or [])


_BATCH = {}     # span_id -> live batch {gen, items(list), meta, ev, client, workers}
_PREP = {}      # span_id -> {days, league(list), at(monotonic), gen}  (prepared, not yet adopted)
_GEN = [0]
PREP_MAX_AGE_S = 20 * 60   # a prepared batch older than this is not adopted


def _batch_live(span_id, gen):
    return (_BATCH.get(span_id) or {}).get("gen") == gen


def _run_background_choices(batch):
    """Background worker (one or two share a batch): takes `(cid, menu, (system,
    user))` items off the batch and decides them. Never touches Kuzu `conn`.
    A batch that was cancelled or replaced (its gen no longer current) stops
    at once and writes NOTHING: a model call already in flight may finish, its
    answer is thrown away.
    """
    span_id = batch["id"]
    gen = batch["gen"]
    meta = batch["meta"]
    try:
        while True:
            with _LOCK:
                if not _batch_live(span_id, gen) or not batch["items"]:
                    break
                cid, menu, messages = batch["items"].pop(0)
            try:
                pick = _decide_prepared(batch["client"], cid, meta, menu, messages)
            except Exception as exc:
                print(f"[span] _span_choice_job decide skipped for {cid}: {exc}")
                pick = fallback_pick(None, cid, meta, menu)
            with _LOCK:
                if not _batch_live(span_id, gen):
                    break   # cancelled while thinking: discard
                _RESULTS.setdefault(span_id, {})[cid] = pick
                pend = _PENDING.get(span_id)
                if isinstance(pend, list) and cid in pend:
                    pend.remove(cid)
                if not pend:
                    batch["ev"].set()
    finally:
        with _LOCK:
            batch["workers"] -= 1
            if _batch_live(span_id, gen) and batch["workers"] <= 0:
                _PENDING[span_id] = []
                batch["ev"].set()
                _BATCH.pop(span_id, None)
            elif not _batch_live(span_id, gen):
                batch["ev"].set()


def add_helper(span_id):
    """While a Span is open, put a SECOND worker on a batch that still has souls
    waiting, if a second lane is free (tick_engine.queue_background gives one
    only during an open span). Safe to call every step; does nothing otherwise."""
    sid = _span_id_of(span_id)
    with _LOCK:
        batch = _BATCH.get(sid)
        if not batch or not batch["items"] or batch["workers"] >= 2:
            return False
        gen = batch["gen"]
    import tick_engine
    if not getattr(tick_engine, "SPAN_OPEN", False):
        return False

    def _span_choice_helper(_evs):
        with _LOCK:
            if (not _batch_live(sid, gen) or batch["workers"] >= 2
                    or not batch["items"]):
                return
            batch["workers"] += 1
        _run_background_choices(batch)

    return bool(tick_engine.queue_background(_span_choice_helper))


def end_batch(span_id):
    """The span is over: stop its workers. A second-lane worker runs on the DIALOGUE slot
    (main._pin_background_slot_by_default), and with Go no longer waiting on the model a short
    span - or Stop on day one - closed with souls still pending, so both workers went on
    deciding the rest of the house for a closed span while the lord's next parley queued behind
    them (review 11-04). Popping the batch makes each worker stop after the call it has in
    flight (the gen check in _run_background_choices); their answers are dropped."""
    sid = _span_id_of(span_id)
    with _LOCK:
        batch = _BATCH.pop(sid, None)
        _PENDING.pop(sid, None)
        ev = _EVENTS.get(sid)
    if ev is not None:
        ev.set()
    return batch is not None


def cancel_prepare(span_id=None):
    """Discard prepared batch(es) that no span has adopted: forget results and
    pending, and stop the workers writing (a model call in flight may finish; its
    answer is dropped). Returns the ids discarded."""
    sid = _span_id_of(span_id) if span_id else None
    gone = []
    with _LOCK:
        for k in list(_PREP.keys()):
            if sid and k != sid:
                continue
            _PREP.pop(k, None)
            _BATCH.pop(k, None)
            _RESULTS.pop(k, None)
            _PENDING.pop(k, None)
            ev = _EVENTS.pop(k, None)
            if ev is not None:
                ev.set()
            gone.append(k)
    return gone


def prepared_for(span_id, days, league):
    """The prepared entry for `span_id` if it matches `days` and `league` and is
    fresh, else None."""
    import time
    sid = _span_id_of(span_id)
    with _LOCK:
        ent = _PREP.get(sid)
        if not ent:
            return None
        if (ent["days"] != int(days)
                or sorted(ent["league"]) != sorted(league or [])
                or time.monotonic() - ent["at"] > PREP_MAX_AGE_S):
            return None
        return dict(ent)


def find_prepared(days, league, start_day):
    """The id of a fresh prepared batch asked for these days, this league and this game
    DAY, else None. The clock is not claimed while the book is open (it is claimed on
    Go), so minutes pass between prepare and Go; the prompt names the span's DATES, which
    are day-grained, so the same day keeps the batch true. Go then takes the batch's own
    id as the span's id (begin) - nothing is re-keyed under a running model call."""
    import time
    with _LOCK:
        for sid, ent in _PREP.items():
            if (ent["days"] == int(days)
                    and sorted(ent["league"]) == sorted(league or [])
                    and int(ent.get("start_day") or 0) == int(start_day)
                    and time.monotonic() - ent["at"] <= PREP_MAX_AGE_S):
                return sid
    return None


def adopt_prepared(span_id, days, league):
    """Go: a prepared batch matching this span becomes the span's own (same id, so
    nothing is copied). Returns True when adopted; on any mismatch the stale
    prepared batch is discarded and the caller starts fresh as before."""
    sid = _span_id_of(span_id)
    ent = prepared_for(sid, days, league)
    with _LOCK:
        if ent is None:
            stale = list(_PREP.keys())
        else:
            stale = [k for k in _PREP.keys() if k != sid]
            _PREP.pop(sid, None)   # adopted: no longer cancellable as a prepare
    for k in stale:
        cancel_prepare(k)
    return ent is not None


def start(conn, client, span, league_cids, lord_id, prepared=None, as_prepare=False):
    """Queue ONE background job on `tick_engine.queue_background` to decide each
    soul in `league_cids` in turn and store results in `_RESULTS[span_id]`.

    All Kuzu reads (`menu_for`, `_snapshot_for_soul`, `build_messages`,
    `_soul_traits_and_roles`) happen on the request thread before queuing.
    The background job receives ONLY the ready `(system, user)` message pairs
    and menus and never touches `conn`.
    A span of 1 day asks no one and returns immediately.
    Never writes `GameState.span_state`.
    """
    span_id = _span_id_of(span)
    days = _span_days_of(span)
    lord_id = _find_lord_id(conn, lord_id) if conn is not None else lord_id
    cids = [
        c for c in dict.fromkeys(league_cids or [])
        if c and c != lord_id
    ]

    ev = threading.Event()
    if days <= 1 or not cids:
        ev.set()
        with _LOCK:
            _RESULTS[span_id] = {}
            _PENDING[span_id] = []
            _EVENTS[span_id] = ev
        return

    prepared_items = []
    if isinstance(prepared, dict):
        for cid in cids:
            entry = prepared.get(str(cid)) or prepared.get(cid)
            if isinstance(entry, dict):
                prepared_items.append((cid, entry.get("menu") or [], entry.get("messages")))
            elif isinstance(entry, (list, tuple)) and len(entry) == 2:
                prepared_items.append((cid, entry[0], entry[1]))
    elif prepared is not None:
        for item in prepared:
            if len(item) == 3:
                cid, menu, messages = item
                prepared_items.append((cid, menu, messages))
    else:
        for cid in cids:
            try:
                menu = menu_for(conn, cid, span, league_cids=cids, lord_id=lord_id)
            except Exception as exc:
                print(f"[span] start menu_for skipped for {cid}: {exc}")
                menu = [{"id": "rest", "text": MENU_TEXTS["rest"], "people": []}]
            try:
                _soul_traits_and_roles(conn, cid)
            except Exception as exc:
                print(f"[span] start _soul_traits_and_roles skipped for {cid}: {exc}")
            try:
                ctx = _snapshot_for_soul(conn, cid, span, lord_id=lord_id)
            except Exception as exc:
                print(f"[span] start _snapshot_for_soul skipped for {cid}: {exc}")
                ctx = {"cid": cid, "name": "someone", "age": None}
            try:
                messages = build_messages(conn, cid, span, menu, ctx)
            except Exception as exc:
                print(f"[span] start build_messages skipped for {cid}: {exc}")
                messages = None
            prepared_items.append((cid, menu, messages))

    span_meta = {"id": span_id, "days": days}
    conn = None  # sever reference so background closures cannot touch Kuzu

    import time
    with _LOCK:
        _GEN[0] += 1
        gen = _GEN[0]
        batch = {"id": span_id, "gen": gen, "items": list(prepared_items),
                 "meta": span_meta, "ev": ev, "client": client, "workers": 1}
        _RESULTS[span_id] = {}
        _PENDING[span_id] = [cid for cid, _m, _msg in prepared_items]
        _EVENTS[span_id] = ev
        _BATCH[span_id] = batch   # replaces (so cancels) any older batch of this id
        if as_prepare:
            _PREP[span_id] = {"days": days, "league": list(cids),
                              "at": time.monotonic(), "gen": gen,
                              "start_day": int((span or {}).get("start_day") or 0)}

    def _span_choice_job(_evs):
        _run_background_choices(batch)

    import tick_engine
    queued = tick_engine.queue_background(_span_choice_job)
    if not queued:
        if client is None or os.environ.get("SOVEREIGN_NO_LLM") == "1":
            _span_choice_job([])
        else:
            def _retry():
                for _ in range(100):
                    if ev.is_set() or not _batch_live(span_id, gen):
                        return
                    if tick_engine.queue_background(_span_choice_job):
                        return
                    time.sleep(0.05)
                if not ev.is_set() and _batch_live(span_id, gen):
                    _span_choice_job([])
            threading.Thread(target=_retry, daemon=True).start()
