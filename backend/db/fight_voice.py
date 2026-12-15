"""The foe's spoken reply to a Taunt, and the words the talk after a fight uses (B8).

No canned voice text: the reply is ALWAYS model-written. When the model is off,
down, slow or returns nothing, `taunt_reply` returns None and the taunt line is
shown with no `say` - there is no stock line to fall back on.

`wound_words` is also what the talk-after-the-fight prompt block uses for the
"Your hurt" / "His hurt" sentences, so both prompts word a wound alike.
"""
from __future__ import annotations

import os

# Opus wrote this (spec B8 1b). It is pasted exactly; only the user message
# varies. NEVER add an example line to it (the model parrots them).
TAUNT_SYSTEM = (
    "You voice one person in the middle of a fight in the eleventh century. The person they are fighting has just\n"
    "taunted them. Write the single thing they shout or snarl back, aloud, right now, between blows: one or two short\n"
    "sentences, breathless, in plain period speech, as this person and no one else. If they were goaded, the words come\n"
    "out hot and reckless and they are already coming on. If they were not, they keep their head: scorn, a cold word, or\n"
    "a refusal to be drawn, as their nature runs. Speak to their foe directly. Use only what the facts below give you;\n"
    "invent no names, places or past events. No stage directions, no actions, no description, no quotation marks.\n"
    "Reply as JSON: {\"line\": \"<the words>\"}."
)

_ORDINALS = ("zeroth", "first", "second", "third", "fourth", "fifth", "sixth", "seventh")


def _rows(conn, query: str, params: dict | None = None) -> list:
    try:
        res = conn.execute(query, params or {})
        out = []
        while res.has_next():
            out.append(res.get_next())
        return out
    except Exception:
        return []


def wound_words(conn, cid: str) -> str:
    """The soul's worst WOUND in plain words: "<severity word> (<detail>)" with no
    "You are", no trailing full stop and no sickness. '' when unhurt.

    Built on `conditions.conditions_of` (kind 'wound' / trait 'Wounded' only),
    `conditions._sev_of` for the severity and `conditions.sev_name` for the word.
    """
    if conn is None or not cid:
        return ""
    try:
        from db import conditions
        conds = conditions.conditions_of(conn, cid) or []
    except Exception:
        return ""
    best = None
    best_sev = 0
    for entry in conds:
        if not isinstance(entry, dict):
            continue
        inner = entry.get("cond") if isinstance(entry.get("cond"), dict) else {}
        is_wound = str(inner.get("kind") or "") == "wound" or entry.get("trait") == "Wounded"
        if not is_wound:
            continue
        try:
            sev = int(conditions._sev_of(entry))
        except Exception:
            sev = 0
        if best is None or sev > best_sev:
            best, best_sev = entry, sev
    if best is None:
        return ""
    try:
        word = str(conditions.sev_name(best) or "").strip()
    except Exception:
        return ""
    detail = str(best.get("detail") or "").strip()
    if not word:
        return ""
    return f"{word} ({detail})" if detail and detail != word else word


def _char_row(conn, cid: str):
    rows = _rows(
        conn,
        "MATCH (c:Character {id: $id}) RETURN c.name, c.gender, coalesce(c.roles, []), "
        "coalesce(c.is_noble, false), coalesce(c.visible_traits, [])",
        {"id": cid},
    )
    return rows[0] if rows else None


def _is_woman(gender) -> bool:
    return str(gender or "").lower().startswith("f")


def _opinion_words(conn, frm: str, to: str) -> str:
    rows = _rows(
        conn,
        "MATCH (a:Character {id: $a})-[r:OPINION_OF]->(b:Character {id: $b}) RETURN r.score",
        {"a": frm, "b": to},
    )
    if not rows or rows[0][0] is None:
        return ""
    try:
        from db.feel_words import approx_opinion
        return str(approx_opinion(int(rows[0][0])) or "")
    except Exception:
        return ""


def build_taunt_user(conn, fight_view: dict, foe_cid: str, player_cid: str, goaded: bool) -> str:
    """The plain facts, one per line. A line with nothing left is OMITTED,
    never filled with a placeholder word."""
    foe_f = (fight_view.get("fighters") or {}).get(foe_cid) or {}
    row = _char_row(conn, foe_cid)
    prow = _char_row(conn, player_cid)
    lines: list[str] = []

    # Who you are.
    if row:
        name, gender, roles, is_noble, vis = row[0], row[1], list(row[2] or []), bool(row[3]), list(row[4] or [])
    else:
        name, gender, roles, is_noble, vis = (foe_f.get("name") or ""), "", [], False, []
    parts: list[str] = []
    if name:
        parts.append(str(name))
    age = foe_f.get("age")
    if age is not None:
        parts.append(f"{int(age)}")
    if gender:
        parts.append("a woman" if _is_woman(gender) else "a man")
    station = ""
    try:
        from db.snapshot_facts import station_word
        station = station_word(roles) or ""
    except Exception:
        station = ""
    if not station and is_noble:
        station = "a noble"
    if station:
        parts.append(station)
    if parts:
        lines.append("Who you are: " + ", ".join(parts) + ".")

    # Your nature (the visible traits only).
    traits = [str(t) for t in vis if t]
    if traits:
        lines.append("Your nature: " + ", ".join(traits) + ".")

    # Your foe: how this soul knows the player (the parley prompt's own gate).
    foe_ref = "a stranger"
    try:
        from db import name_knowledge as _nk
        pname = (prow[0] if prow else None) or "the lord"
        pp = _nk.perceived_player(conn, foe_cid, {"id": player_cid, "name": pname})
        if pp.get("known"):
            foe_ref = str(pp.get("label") or pname)
    except Exception:
        pass
    foe_parts = [foe_ref]
    if prow and prow[1]:
        foe_parts.append("a woman" if _is_woman(prow[1]) else "a man")
    lines.append("Your foe: " + ", ".join(foe_parts) + ".")

    # Your regard for your foe.
    regard = _opinion_words(conn, foe_cid, player_cid)
    if regard:
        lines.append(f"Your regard for your foe: {regard}.")

    # The fight.
    pf = (fight_view.get("fighters") or {}).get(player_cid) or {}
    try:
        from db import fight as _fight
        steel_f = None
        for f in (foe_f, pf):
            if f and _fight._weapon_info(f.get("weapon", "fists"))["dl"] >= 1:
                steel_f = f
                break
        if steel_f is not None:
            label = _fight._weapon_info(steel_f.get("weapon", "fists"))["label"]
            how = f"with steel ({label})"
        else:
            how = "with fists"
    except Exception:
        how = "with fists"
    n = int(fight_view.get("exchange", 0) or 0)
    ordinal = _ORDINALS[n] if 0 < n < len(_ORDINALS) else f"{n}th"
    lines.append(f"The fight: {how}, the {ordinal} exchange.")

    # Hurts (omitted when unhurt).
    mine = wound_words(conn, foe_cid)
    if mine:
        lines.append(f"Your hurt: {mine}.")
    theirs = wound_words(conn, player_cid)
    if theirs:
        lines.append(f"Your foe's hurt: {theirs}.")

    lines.append(
        "Your foe just taunted you, and "
        + ("your temper has snapped." if goaded else "you keep your head.")
    )
    return "\n".join(lines)


def _clean_line(line: str) -> str:
    """Speech only: no stage direction, no [bracket], no copied stamp."""
    try:
        from db.name_knowledge import strip_narration
        line = strip_narration(line)
    except Exception:
        pass
    try:
        from dialogue_actions import _BRACKET_RE
        line = _BRACKET_RE.sub("", line)
    except Exception:
        pass
    try:
        from db import when as _when
        line = _when.strip_copied_stamp(line)
    except Exception:
        pass
    line = " ".join(str(line or "").split()).strip()
    line = line.strip('"“”').strip()
    return line[:200].strip()


def taunt_reply(client, conn, fight_view: dict, foe_cid: str, player_cid: str,
                goaded: bool) -> str | None:
    """The foe's one shouted line, or None. Never raises, never invents a line."""
    if os.environ.get("SOVEREIGN_NO_LLM") == "1":
        return None
    if client is None:
        return None
    try:
        import mainref
        m = mainref.live_main()
        if m is None or not m._llama_answers():
            print("[fight] taunt reply skipped: the model is not answering")
            return None
    except Exception as exc:
        print(f"[fight] taunt reply skipped: {exc}")
        return None
    try:
        user = build_taunt_user(conn, fight_view, foe_cid, player_cid, goaded)
        import llm_util
        data = llm_util.chat_json(client, TAUNT_SYSTEM, user, temperature=0.9,
                                  max_tokens=160, timeout=8.0)
        if not isinstance(data, dict):
            print("[fight] taunt reply skipped: no answer")
            return None
        line = _clean_line(str(data.get("line") or ""))
    except Exception as exc:
        print(f"[fight] taunt reply skipped: {exc}")
        return None
    if not line:
        print("[fight] taunt reply skipped: empty line")
        return None
    return line
