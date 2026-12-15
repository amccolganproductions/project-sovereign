"""The editor: the lord's own words, as they actually come out.

Every earlier rewrite lane in this codebase (dialogue_actions, name_knowledge)
quarantined itself to the NARRATION channel and swore never to touch a spoken
word. This module crosses that line on purpose, for the PLAYER ALONE, and only
while the player is ignoring the state of their own body: drunk, exhausted,
starving, or frayed past the stress line. The NPCs already play their own
condition through their trait cards; the player has no one to make them.

The contract, and why each clause exists:

- STRONG conditions only (user decision 2026-09-11). Tipsy, tired, peckish and
  the social wants show on the HUD and in the dice, never in the words. When
  nothing strong is on, `condition_of` says so and no completion is made.
- The typed line is NEVER lost. Any failure — model down, timeout, bad JSON, a
  reasoning leak, a line that grew too long or grew a bracket — returns the
  original text unchanged. A prose lane must never fall back to
  `reasoning_content` (the 09-07 leak), so this makes its own call rather than
  using llm_util.chat_json, which does.
- Slot 1 only. The dialogue slot holds the parley's ~11k cached prefix; the
  pin in main.py sends slot-less completions to BACKGROUND_SLOT_ID already,
  and the id_slot below states it outright so a future un-pinning cannot
  quietly move this onto slot 0.
- The system prompt is one byte-stable constant so its own prefix reuses
  across calls. Everything that varies rides the user message.
- No example lines in the prompt. The model parrots quoted samples; it is told
  the HABITS of each condition and left to write.
"""
from __future__ import annotations

import json
import re
import time

STRESS_LINE = 70
STRONG_CARDS = ("Drunk", "Exhausted")
# A vampire lord's thirst at needs.THIRST_STRONG_BANDS (vampire epic): split
# cleanly between Parched and Ravenous for both the editor and HUD chips.
THIRST_CARD = "Parched"
THIRST_RAVENOUS_CARD = "Ravenous"
THIRST_CARDS = {"parched": THIRST_CARD, "ravenous": THIRST_RAVENOUS_CARD}

# The settings-menu switch. Off, the editor never runs and the payload's
# editor_active stays false (so the warning line hides); the bars, the dice
# and the cards are untouched by it — only the words are spared.
ENABLED = True


def set_enabled(on):
    global ENABLED
    ENABLED = bool(on)
    print(f"[editor] {'on' if ENABLED else 'off'} (settings)")
    return ENABLED

# A bracket the editor invents would reach _execute_player_tokens as an order.
_BRACKET_RE = re.compile(r"\[[^\]]*\]")


# ---------------------------------------------------------------------------
# What is on the lord
# ---------------------------------------------------------------------------
def condition_of(conn, player, now_min):
    """The strong conditions the player is carrying right now.

    Returns {"active": bool, "cards": [...], "strong": [...], "stress": int,
    "mood": str, "hunger_band": str|None, "thirst_band": str|None}. `cards`
    is every active card (for the HUD); `strong` is the subset that turns
    the editor on. thirst_band is None for a mortal lord."""
    out = {"active": False, "cards": [], "strong": [], "stress": 0,
           "mood": "", "hunger_band": None, "thirst_band": None}
    if not player or not player.get("id"):
        return out
    cid = player["id"]
    try:
        from db import temp_traits_engine as _tte
        out["cards"] = [t.get("trait") for t in
                        (_tte.get_active_temp_traits(conn, cid, now_min) or [])
                        if t.get("trait")]
    except Exception as e:
        print(f"[editor] cards unreadable: {e}")
    try:
        from db import needs as _needs
        out["thirst_band"] = _needs.thirst_band(
            _needs.thirst_level(conn, cid, now_min))
    except Exception as e:
        print(f"[editor] needs unreadable: {e}")
    try:
        out["stress"] = int(player.get("stress") or 0)
    except (TypeError, ValueError):
        out["stress"] = 0
    try:
        import mainref
        M = mainref.live_main()
        out["mood"] = str(M.mood_for(player, now_min) or "")
    except Exception:
        out["mood"] = ""

    strong = [c for c in STRONG_CARDS if c in out["cards"]]
    try:
        from db.needs import THIRST_STRONG_BANDS as _tsb
    except Exception:
        _tsb = ("parched", "ravenous")
    if out["thirst_band"] is not None and out["thirst_band"] in _tsb:
        strong.append(THIRST_CARDS.get(out["thirst_band"], THIRST_CARD))
    if out["stress"] >= STRESS_LINE:
        strong.append("Frayed")
    # While a span is open the lord has not had the days to rest: the energy
    # bar reads what compressed time did, not what he chose. Drunk and the rest stand.
    try:
        from db import span_engine as _span
        if _span.is_open(conn):
            strong = [c for c in strong if c != "Exhausted"]
    except Exception as e:
        print(f"[editor] span check skipped: {e}")
    out["strong"] = strong
    out["active"] = bool(strong) and ENABLED
    return out


# ---------------------------------------------------------------------------
# The prompt — one constant, never interpolated
# ---------------------------------------------------------------------------
_EDITOR_SYS = (
    "You are the body of a character in a grounded life-sim set in England in the year 1066. "
    "The player has typed what their character means to say or do. You return what actually comes out, "
    "because the character is in a state the player is ignoring. You are not a narrator and not a judge: "
    "you are the wine, the sleeplessness, the empty belly, or the frayed nerves, and you show in the words "
    "and the small movements exactly as they would.\n\n"
    "THE STATE arrives in the user message as one or more conditions. This is how each one shows:\n"
    "- DRUNK: words run together and lose their edges; a thought is begun, dropped, and picked up wrong; "
    "the same point is made twice; the mood swings between fond and quarrelsome inside one breath; a private "
    "thing is said aloud that a sober man would keep; volume and distance are misjudged; the body sways, leans "
    "on whatever is near, gestures too large and too close.\n"
    "- EXHAUSTED: sentences trail off before their end; the name that was meant is lost and not found, so the "
    "speaker falls back on plain address; the answer is to the question before last; small things draw a short "
    "temper; the eyes are rubbed, the yawn is not hidden, the speaker sits or leans when standing was meant.\n"
    "- STARVING: every thought bends toward food; attention will not hold on the matter at hand; the speaker is "
    "curt and wants the talk over; the hands are unsteady and standing brings a faintness; the bread on the board "
    "is noticed before the man speaking.\n"
    "- FRAYED: courtesy comes out barbed; a warm gesture turns dismissive or impatient; the speaker interrupts, "
    "snaps, cuts a matter short, answers a kindness with sarcasm; the jaw is set, the hands are busy, the look "
    "goes past the listener. Deliberate warmth from the player is exactly what the fraying spoils.\n"
    "Two or more conditions compound; do not pick one and ignore the rest.\n\n"
    "THE SPEAKER'S NATURE is given as traits. Let it colour how the state shows (a hot temper drinks angry, a "
    "gentle one drinks maudlin), but never name a trait and never reveal anything marked as hidden.\n\n"
    "LAWS:\n"
    "- Keep the AIM. Whatever the speaker was trying to get done is still what they are trying to get done, "
    "done badly. Do not change who is addressed. Do not answer for the listener.\n"
    "- Add NOTHING to the world. No new names, places, events, or facts. Name nobody who is not in the list of "
    "people present. Never add a physical act against a person: no striking, seizing, kissing, shoving, or "
    "drawing a weapon that the player did not write. Never reveal a secret.\n"
    "- Keep the form. First person stays first person. Spoken words stay bare; actions and gestures sit between "
    "asterisks, as in the original. Anything already between asterisks may be reshaped to fit the state. If the "
    "original had no asterisked action you may add ONE short one. Never add or alter square brackets.\n"
    "- Keep it short. No longer than half again the original. A one-word line stays near one word.\n"
    "- Keep the age. Plain English of the period; no modern words, no stage directions, no commentary.\n"
    "- If the state would not show in a line this short or this plain, return it unchanged.\n\n"
    "Return STRICT JSON only, no prose before or after: "
    "{\"line\": \"<the line as it comes out>\", \"changed\": <true|false>}"
)

_CHANNEL_NOTE = {
    "parley": "CHANNEL: a spoken turn in conversation, with the people listed present and listening.",
    "deed": ("CHANNEL: a deed the speaker is doing alone, described in the first person. Keep the verb and "
             "its object exactly; the state shows in HOW it is done, never in a different deed. A harmless "
             "act must not become an attack on anyone."),
    "letter": ("CHANNEL: a letter in the speaker's own hand. The state shows in wandering lines, a sentence "
               "abandoned and begun again, a bluntness the sober hand would soften, a matter repeated. Keep "
               "the greeting, the request, and the recipient."),
    "motion": ("CHANNEL: words put before the council of the house. The state shows in a case argued out of "
               "order, a point made twice, a slight to a councillor the sober man would not give. Keep the "
               "motion itself."),
}


def _nature_lines(player):
    vis = player.get("visible_traits") or player.get("traits") or []
    hid = player.get("hidden_traits") or []
    if isinstance(vis, str):
        vis = [t.strip() for t in vis.split(",") if t.strip()]
    if isinstance(hid, str):
        hid = [t.strip() for t in hid.split(",") if t.strip()]
    parts = []
    if vis:
        parts.append("NATURE: " + ", ".join(str(t) for t in vis[:8]))
    if hid:
        parts.append("NATURE (hidden, never to be named): " + ", ".join(str(t) for t in hid[:4]))
    return "\n".join(parts)


# ORCHESTRATOR TEXT — how a vampire lord's thirst shows, for the condition
# _EDITOR_SYS does not describe. It rides the USER message (only when the
# thirst is on), so the system prompt stays one byte-stable constant.
# Minimal factual placeholder.
_THIRST_STATE_NOTE = (
    "- PARCHED: the speaker has gone too long without blood. "
    "The hunger presses under the words and is never named aloud: the "
    "sentences come shorter and tighter, the gaze strays to the "
    "listener's throat, and courtesy costs effort."
)
_RAVENOUS_STATE_NOTE = (
    "- RAVENOUS: the speaker is starving for blood and near the edge of control. "
    "Speech comes clipped and breathless, patience fails at once, and the pulse "
    "in every throat drowns out the talk — yet the true nature is never named aloud."
)

# Mechanical leak guard (AGENTS.md LLM Prompt Law #3): reject any model rewrite
# that slips secret-betraying words absent from the player's typed line.
_LEAK_RE = re.compile(
    r"\b(?:vampires?|vampiric|vampyres?|fangs?|fanged|bloodsuckers?|undead|nosferatu)\b",
    re.I,
)


def _user_block(text, condition, player, channel, present):
    strong = condition.get("strong") or []
    words = []
    for c in strong:
        words.append({"Drunk": "DRUNK", "Exhausted": "EXHAUSTED",
                      "Starving": "STARVING", "Frayed": "FRAYED",
                      THIRST_CARD: "PARCHED",
                      THIRST_RAVENOUS_CARD: "RAVENOUS"}.get(c, c.upper()))
    lines = [
        _CHANNEL_NOTE.get(channel, _CHANNEL_NOTE["parley"]),
        "STATE: " + ", ".join(words),
    ]
    if THIRST_CARD in strong:
        lines.append(_THIRST_STATE_NOTE)
    if THIRST_RAVENOUS_CARD in strong:
        lines.append(_RAVENOUS_STATE_NOTE)
    mood = condition.get("mood")
    if mood:
        lines.append(f"MOOD UNDERNEATH: {mood}")
    nat = _nature_lines(player or {})
    if nat:
        lines.append(nat)
    if present:
        lines.append("PEOPLE PRESENT: " + ", ".join(str(p) for p in present[:12]))
    else:
        lines.append("PEOPLE PRESENT: nobody named")
    lines.append("")
    lines.append("WHAT THE PLAYER TYPED:")
    lines.append(text)
    return "\n".join(lines)


# ---------------------------------------------------------------------------
# The call
# ---------------------------------------------------------------------------
# How far a rewrite may grow, per channel. A spoken turn stays close to its
# length; a letter or a motion is told to wander and repeat, and the scenario
# showed the parley cap rejecting EVERY drunk motion — the lord went to the
# table sober by arithmetic.
_GROWTH = {"parley": (1.5, 40), "deed": (1.5, 40), "letter": (2.2, 120),
           "motion": (2.2, 120)}


def _sane(original, line, channel="parley", hidden_traits=None):
    """Every way the model can hand back something that must not go out."""
    if not isinstance(line, str):
        return False
    s = line.strip()
    if not s:
        return False
    try:
        from llm_util import looks_like_thinking
        if looks_like_thinking(s):
            return False
    except Exception:
        pass
    mult, slack = _GROWTH.get(channel, _GROWTH["parley"])
    if len(s) > int(len(original) * mult) + slack:
        return False
    if len(_BRACKET_RE.findall(s)) != len(_BRACKET_RE.findall(original)):
        return False
    low = s.lower()
    if low.startswith(("{", "here is", "sure", "as the", "the line")):
        return False
    # Reject accidental secret / vampire-jargon disclosures not in original.
    orig_low = (original or "").lower()
    for m in _LEAK_RE.finditer(s):
        if m.group(0).lower() not in orig_low:
            return False
    hids = hidden_traits or ()
    if isinstance(hids, str):
        hids = [t.strip() for t in hids.split(",") if t.strip()]
    for tr in hids:
        tok = str(tr or "").strip()
        if len(tok) >= 4 and re.search(rf"\b{re.escape(tok)}\b", s, re.I) \
                and not re.search(rf"\b{re.escape(tok)}\b", original or "", re.I):
            return False
    return True


def edit_line(client, text, condition, player, channel="parley", present=None,
              timeout=6.0):
    """The typed line as it comes out. Returns (line, changed).

    Never raises; every failure returns (text, False)."""
    if client is None or not text or not (condition or {}).get("active"):
        return text, False
    t0 = time.time()
    try:
        extra = {"thinking_budget_tokens": 0}
        try:
            import mainref
            slot = getattr(mainref.live_main(), "BACKGROUND_SLOT_ID", None)
            if slot is not None:
                extra["id_slot"] = slot
        except Exception:
            pass
        resp = client.chat.completions.create(
            model="default",
            messages=[
                {"role": "system", "content": _EDITOR_SYS},
                {"role": "user", "content": _user_block(text, condition, player,
                                                        channel, present)},
            ],
            response_format={"type": "json_object"},
            temperature=0.8,
            # A letter may run to 2500 characters (2026-11-03): its rewrite
            # needs room in tokens and time, or the hand that holds the pen
            # would only ever touch short letters.
            max_tokens=(max(320, len(text) // 3 + 160) if channel == "letter" else 320),
            timeout=(max(timeout, 6.0 + len(text) / 150.0) if channel == "letter" else timeout),
            extra_body=extra,
        )
        raw = (resp.choices[0].message.content or "").strip()
        if not raw:
            # A thinking trace is not a line. Say so and keep the player's words.
            print(f"[editor] {channel}: empty content, keeping the typed line")
            return text, False
        from llm_util import extract_json_block
        data = json.loads(extract_json_block(raw))
        line = data.get("line") if isinstance(data, dict) else None
        if not _sane(text, line, channel,
                     hidden_traits=(player or {}).get("hidden_traits")):
            print(f"[editor] {channel}: rejected reply "
                  f"({(line or '')[:60]!r}), keeping the typed line")
            return text, False
        line = line.strip()
        changed = line != text.strip()
        print(f"[editor] {channel} {'+'.join(condition.get('strong') or [])}: "
              f"{'changed' if changed else 'unchanged'} "
              f"({int((time.time() - t0) * 1000)} ms)")
        return line, changed
    except Exception as e:
        print(f"[editor] {channel}: failed ({e}), keeping the typed line")
        return text, False


def edit_if_needed(conn, client, player, text, now_min, channel="parley",
                   present=None):
    """The one door the call sites use. Reads the condition, edits only when a
    strong condition is on, and reports what it did.

    Returns {"line": str, "changed": bool, "active": bool, "strong": [...],
             "cards": [...]}."""
    cond = condition_of(conn, player, now_min)
    if not cond["active"]:
        return {"line": text, "changed": False, "active": False,
                "strong": [], "cards": cond["cards"]}
    line, changed = edit_line(client, text, cond, player, channel=channel,
                              present=present)
    return {"line": line, "changed": changed, "active": True,
            "strong": cond["strong"], "cards": cond["cards"]}
