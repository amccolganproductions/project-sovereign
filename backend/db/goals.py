"""Short-term goal records for souls (goals epic G1).

Idle decisions carry the NPC's real motive in decision['reasoning'] (e.g.
"[actor] Lleucu of Blackthorn: follow_person -> follow:begin (I must see what
Gunnora Hale seeks with my husband...)"). This module maintains a structured
short-term goal record per soul, stored in a dedicated MemoryNode, read by the
idle engine and parley.
"""
import json
import os as _os
import sys as _sys

_BACKEND = _os.path.dirname(_os.path.dirname(_os.path.abspath(__file__)))
if _BACKEND not in _sys.path:
    _sys.path.insert(0, _BACKEND)

try:
    from scene_context import clock_str
except ImportError:
    def clock_str(minute):
        m_int = int(minute or 0)
        h = (m_int // 60) % 24
        m = m_int % 60
        ampm = "AM" if h < 12 else "PM"
        dh = h % 12 or 12
        return f"{dh}:{m:02d} {ampm}"

AIM_PHRASE = {
    "follow_person": "you set out to follow",
    "seek_person": "you went looking for",
    "confront_person": "you went to confront",
    "begin_courtship": "you set out to win",
    "begin_scheme": "you began a scheme against",
    "seek_intimacy": "you sought to lie with",
    "feed": "you stalked, meaning to feed on,",
    "work": "you set to your work",
    "mend_health": "you withdrew to mend your health",
    "devotion": "you turned to prayer and devotion",
    "play_social": "you sought easy company",
    "errand": "you went out on an errand",
}

GOAL_HEADER = (
    "WHAT YOU HAVE BEEN ABOUT (your own purposes of these hours — known to you "
    "alone; tell them, keep them or lie about them, as suits you):"
)


def trim_why(text, limit=240):
    """Trim a reason to <=limit chars at a word boundary, adding '...' if cut."""
    if not text:
        return ""
    text = str(text).strip()
    if len(text) <= limit:
        return text
    target_len = limit - 3
    sliced = text[:target_len]
    last_space = sliced.rfind(" ")
    if last_space > 0:
        return sliced[:last_space].rstrip() + "..."
    return sliced.rstrip() + "..."


def _load_goals(conn, cid):
    try:
        mem_id = f"mem_goal_{cid}"
        res = conn.execute(
            "MATCH (m:MemoryNode {id: $id}) RETURN m.subjective_summary",
            {"id": mem_id},
        )
        if res.has_next():
            row = res.get_next()
            if row and row[0]:
                data = json.loads(row[0])
                if isinstance(data, list):
                    return data
    except Exception as e:
        print(f"[goals] _load_goals failed for {cid}: {e}")
    return []


def _save_goals(conn, cid, recs, now_min):
    try:
        mem_id = f"mem_goal_{cid}"
        text = json.dumps(recs)
        try:
            from db import drama_engine as de
            day = de.date_of_abs(now_min)
        except Exception:
            import datetime
            day = datetime.date.fromordinal(int(now_min) // 1440)

        res = conn.execute(
            "MATCH (m:MemoryNode {id: $id}) RETURN m.id",
            {"id": mem_id},
        )
        if res.has_next():
            conn.execute(
                "MATCH (m:MemoryNode {id: $id}) SET m.subjective_summary = $s, "
                "m.current_date = $d, m.current_time = $t",
                {"id": mem_id, "s": text, "d": day, "t": int(now_min) % 1440},
            )
        else:
            conn.execute(
                "CREATE (m:MemoryNode {id: $id, subjective_summary: $s, "
                "memory_type: 'goal', current_date: $d, current_time: $t, "
                "importance: 5, emotional_resonance: 4, moments: '', deed_id: ''})",
                {"id": mem_id, "s": text, "d": day, "t": int(now_min) % 1440},
            )
            conn.execute(
                "MATCH (c:Character {id: $c}), (m:MemoryNode {id: $m}) "
                "CREATE (c)-[:HAS_MEMORY]->(m)",
                {"c": cid, "m": mem_id},
            )
    except Exception as e:
        print(f"[goals] _save_goals failed for {cid}: {e}")


def record_goal(conn, cid, rec, now_min):
    """Load list; drop records with until_min <= now_min; mark every other OPEN

    record 'done'; remove any record with same aim+whom_id; append rec; keep the
    3 newest by set_min; save.
    """
    try:
        recs = _load_goals(conn, cid)
        # drop records with until_min <= now_min
        recs = [r for r in recs if int(r.get("until_min", 0)) > now_min]
        # mark every other OPEN record 'done' (a new pursuit supersedes the old)
        for r in recs:
            if r.get("state") == "open":
                r["state"] = "done"
        # remove any record with same aim+whom_id
        target_aim = rec.get("aim")
        target_whom = rec.get("whom_id")
        recs = [
            r for r in recs
            if not (r.get("aim") == target_aim and r.get("whom_id") == target_whom)
        ]
        # append rec
        new_rec = dict(rec)
        if "state" not in new_rec:
            new_rec["state"] = "open"
        if "why" in new_rec:
            new_rec["why"] = trim_why(new_rec["why"], 240)
        recs.append(new_rec)
        # keep the 3 newest by set_min
        recs.sort(key=lambda r: int(r.get("set_min", 0)))
        recs = recs[-3:]
        # save
        _save_goals(conn, cid, recs, now_min)
    except Exception as e:
        print(f"[goals] record_goal failed for {cid}: {e}")


def mark_done(conn, cid, aim, whom_id, now_min):
    """Set state 'done' on the matching open record (aim None = any aim for that whom).

    No-op if none.
    """
    try:
        recs = _load_goals(conn, cid)
        changed = False
        for r in recs:
            if r.get("state") == "open":
                if r.get("whom_id") == whom_id and (aim is None or r.get("aim") == aim):
                    r["state"] = "done"
                    changed = True
        if changed:
            _save_goals(conn, cid, recs, now_min)
    except Exception as e:
        print(f"[goals] mark_done failed for {cid}: {e}")


def live_goals(conn, cid, now_min):
    """List of records with until_min > now_min (open AND done), oldest first."""
    try:
        recs = _load_goals(conn, cid)
        live = [r for r in recs if int(r.get("until_min", 0)) > now_min]
        live.sort(key=lambda r: int(r.get("set_min", 0)))
        return live
    except Exception as e:
        print(f"[goals] live_goals failed for {cid}: {e}")
        return []


def render_goal_lines(recs):
    """Render each record as:

    f"- since {clock_str(rec['set_min'])}: {AIM_PHRASE[rec['aim']]} {rec['whom_name']}{' — done now' if rec['state']=='done' else ''}. Your reason then, in your own words: {rec['why']}"
    """
    try:
        lines = []
        for rec in (recs or []):
            try:
                aim = rec.get("aim")
                phrase = AIM_PHRASE.get(aim, str(aim))
                whom = rec.get("whom_name") or ""
                done_suffix = " — done now" if rec.get("state") == "done" else ""
                s_min = int(rec.get("set_min") or 0)
                why = rec.get("why") or ""
                whom_part = f" {whom}" if whom else ""
                line = (
                    f"- since {clock_str(s_min)}: {phrase}{whom_part}"
                    f"{done_suffix}. Your reason then, in your own words: {why}"
                )
                lines.append(line)
            except Exception as e_item:
                print(f"[goals] render_goal_lines item failed: {e_item}")
        return lines
    except Exception as e:
        print(f"[goals] render_goal_lines failed: {e}")
        return []
