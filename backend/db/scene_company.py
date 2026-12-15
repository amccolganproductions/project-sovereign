"""Persist and restore the lord's company across save/load.

Shape on GameState.scene_company  (JSON string, nullable):

    {
      "room":   "<room id the lord stood in>",
      "parley": ["<cid>", ...],
      "follow": {"<cid>": {"abreast": true, ...}, ...},
      "present": ["<cid>", ...],
      "saved_min": <absolute game-minute when the snapshot was taken>,
      "formal": {...},          # only mid-sitting: parley_session.formal_snapshot()
      "parley_votes": {...}     # only mid-sitting: cid -> for/against/abstain
      "holds": [{...}, ...]     # held poses of the open talk, once per pair
                                # (idle_engine.snapshot_holds); restored only
                                # with that talk, and only while still true
    }

Only written at save/quit; restored at the next boot (once), then cleared so
a second boot does not double-restore.  A stale or broken snapshot is
harmless: restore validates every member against the live world.
"""
from __future__ import annotations

import json
from typing import Any


def infer_transcript_kind(speaker_name: str, text: str, speaker_id: str | None = None) -> str:
    """Infer the transcript entry kind ('speech', 'beat', 'act', 'thought', 'narration')."""
    if speaker_name == "Narrator" or speaker_id == "narrator":
        return "narration"
    t = (text or "").strip()
    if t.startswith("[thought]") or t.lower().startswith("thought:"):
        return "thought"
    try:
        from db.when import is_stage_direction
        if is_stage_direction(t):
            return "beat"
    except Exception:
        if len(t) >= 2 and t.startswith("*") and t.endswith("*") and '"' not in t:
            return "beat"
    return "speech"


def build_restored_transcript(
    history: list,
    player_id: str | None = None,
    player_name: str | None = None,
    name_to_cid: dict[str, str] | None = None,
) -> list[dict]:
    """Build the client contract transcript array from history entries.

    Client contract:
    [
        {
            "speaker_id": "<cid or 'player'>",
            "speaker_name": "<name>",
            "kind": "speech" | "beat" | "act" | "thought" | "narration",
            "text": "<text>",
            "whisper": <bool>
        }, ...
    ]
    Chronological order. Private thoughts are excluded (live client does not show them).
    """
    out: list[dict] = []
    names = name_to_cid or {}

    for item in (history or []):
        if isinstance(item, dict):
            sp_name = item.get("speaker_name") or item.get("speaker") or "Someone"
            sp_id = item.get("speaker_id") or item.get("cid")
            raw_text = item.get("text") or ""
            voice = item.get("voice") or ("whisper" if item.get("whisper") else None)
            whisper = (voice == "whisper")
            kind = item.get("kind")
        elif isinstance(item, (tuple, list)) and len(item) >= 2:
            sp_name = item[0]
            raw_text = str(item[1])
            sp_id = None
            voice = getattr(item[1], "voice", None)
            whisper = (voice == "whisper")
            kind = None
            if len(item) >= 3:
                if isinstance(item[2], str):
                    sp_id = item[2]
                elif isinstance(item[2], dict):
                    sp_id = item[2].get("speaker_id") or item[2].get("cid")
                    if "voice" in item[2]:
                        voice = item[2].get("voice")
                        whisper = (voice == "whisper")
                    elif "whisper" in item[2]:
                        whisper = bool(item[2].get("whisper", False))
                    kind = item[2].get("kind")
            if len(item) >= 4 and isinstance(item[3], bool):
                whisper = item[3]
        else:
            continue

        if not sp_id:
            if sp_name == player_name or sp_name in ("the lord", "You") or (player_id and sp_name == player_id):
                sp_id = "player"
            elif sp_name == "Narrator":
                sp_id = "narrator"
            elif sp_name in names:
                sp_id = names[sp_name]
            else:
                sp_id = ""

        if not kind:
            kind = infer_transcript_kind(sp_name, raw_text, sp_id)

        # Exclude anything the player must not see: thoughts are never shown in live parley turns
        if kind == "thought":
            continue

        out.append({
            "speaker_id": sp_id or ("player" if sp_name == player_name else "narrator" if sp_name == "Narrator" else ""),
            "speaker_name": sp_name,
            "kind": kind,
            "text": raw_text,
            "whisper": whisper,
        })

    return out


def snapshot_scene_company(
    player_room: str | None,
    parley_members: set[str],
    follow_notes: dict[str, dict],
    player_id: str | None,
    now_min: int | float,
    character_locations: dict | None = None,
    *,
    session_history: Any | None = None,
    character_moods: dict | None = None,
    is_whispering: bool = False,
    player_whispering: bool = False,
    parley_stances: dict | None = None,
    turns_since_last_speech: dict | None = None,
    parley_poses: dict | None = None,
    parley_entry_reason: dict | None = None,
    seek_context: dict | None = None,
    pending_opener: str | None = None,
    talk_lines: dict | None = None,
    parley_requested_room: Any | None = None,
    conn: Any | None = None,
    formal: dict | None = None,
    parley_votes: dict | None = None,
    holds: list | None = None,
    player_walk: dict | None = None,
    intimacy: dict | None = None,
) -> str | None:
    """Build the JSON snapshot.  Returns None when there is nothing to keep.

    ``character_locations`` is the whole locations dict.  Every NPC whose
    current room == player_room is saved in "present" so that they are
    restored to the same room on load (not just company members).

    When a parley is open, also stores transcript (capped at 60 entries) and
    per-member conversational state (moods, whisper flags, stances, poses,
    turns since last speech, entry reasons, requested room).
    """
    if not player_room or not player_id:
        return None

    # parley: everyone except the player himself
    parley = sorted(cid for cid in parley_members if cid != player_id)

    # follow: only tails whose target is the player
    follow: dict[str, dict] = {}
    for cid, note in follow_notes.items():
        if cid == player_id:
            continue
        f = note.get("follow")
        if not f:
            continue
        if not f.get("is_player"):
            # An NPC<->NPC ARM walk (handshake.settle, reason "hold") inside
            # the open talk round-trips too (plans/walk-together.md P1): it is
            # a hold of the talk, and a talk that is restored must not lose
            # it. Only when BOTH are in the saved parley - a pair's arm
            # elsewhere belongs to no restored talk (law 7: no hold without a
            # talk), and restore forces its owner into the lord's room.
            tc = f.get("t_cid")
            if (f.get("abreast") and f.get("reason") == "hold"
                    and cid in parley and tc in parley):
                follow[cid] = {"abreast": True, "hold": "arm", "t_cid": tc,
                               "t_name": f.get("t_name")}
            continue
        # `hold` is the walking-hold KIND the note stands for (idle_engine.
        # WALKING_HOLDS): an abreast note is an arm. Hand in hand lives in
        # `holds` below, not here.
        follow[cid] = {"abreast": bool(f.get("abreast")),
                       "hold": "arm" if f.get("abreast") else None}

    # lead: active leads whose target is the player (P3.7, G#35)
    lead: dict[str, dict] = {}
    for cid, note in follow_notes.items():
        if cid == player_id or not isinstance(note, dict):
            continue
        ld = note.get("lead")
        if not ld or ld.get("t_cid") != player_id:
            continue
        dest = ld.get("dest")
        if not dest:
            continue
        lead[cid] = {
            "dest": dest,
            "dest_name": ld.get("dest_name") or "",
            "seeker_name": ld.get("seeker_name") or "",
        }

    # present: every NPC in the lord's room right now (excluding the player)
    present: list[str] = []
    if character_locations:
        present = sorted(
            cid for cid, rm in character_locations.items()
            if rm == player_room and cid != player_id)

    # A live sitting is company even when the lord stands alone (bug inbox
    # 10-21 eve: a table sitting WITHOUT him while he is alone in his solar
    # saved nothing, and the reload lost its register - the next tick sat it
    # again from scratch).
    _sitting = isinstance(formal, dict) and bool(formal.get("live"))
    if not parley and not follow and not lead and not present and not _sitting:
        return None

    data: dict[str, Any] = {
        "room": player_room,
        "parley": parley,
        "follow": follow,
        "present": present,
        "saved_min": int(now_min) if now_min is not None else 0,
    }
    if lead:
        data["lead"] = lead

    # A COUNCIL SITTING IS PART OF THE COMPANY. The formal register
    # (parley_session._formal) and the division's votes (main.parley_votes) were
    # memory-only, so a save mid-sitting reloaded the table as a plain parley
    # and every /api/council/* door answered 409 "No council sits". `formal` is
    # parley_session.formal_snapshot() (plain JSON, None when no council sits);
    # an old save simply has no such key and restores nothing.
    if isinstance(formal, dict) and formal.get("live"):
        data["formal"] = formal
        data["parley_votes"] = {
            str(cid): str(v) for cid, v in (parley_votes or {}).items()
            if v}

    if parley:
        name_to_cid: dict[str, str] = {}
        player_name = "the lord"
        if conn and player_id:
            try:
                pn_row = _query_one(
                    conn,
                    "MATCH (c:Character {id: $cid}) RETURN c.name",
                    {"cid": player_id})
                if pn_row and pn_row[0]:
                    player_name = pn_row[0]
                    name_to_cid[player_name] = "player"
            except Exception:
                pass
        if conn:
            for cid in parley:
                try:
                    cn_row = _query_one(
                        conn,
                        "MATCH (c:Character {id: $cid}) RETURN c.name",
                        {"cid": cid})
                    if cn_row and cn_row[0]:
                        name_to_cid[cn_row[0]] = cid
                except Exception:
                    pass

        # Cap the stored transcript to at most 60 entries
        MAX_HISTORY = 60
        raw_hist = list(session_history or [])
        if len(raw_hist) > MAX_HISTORY:
            raw_hist = raw_hist[-MAX_HISTORY:]

        saved_history = []
        for item in raw_hist:
            if isinstance(item, dict):
                sp_name = item.get("speaker_name") or item.get("speaker") or "Someone"
                sp_id = item.get("speaker_id") or item.get("cid")
                tx = item.get("text") or ""
                at = item.get("at")
                to = item.get("to")
                to_id = item.get("to_id")
                voice = item.get("voice") or ("whisper" if item.get("whisper") else None)
                whisper = (voice == "whisper")
                kind = item.get("kind")
            elif isinstance(item, (tuple, list)) and len(item) >= 2:
                sp_name = item[0]
                tx = item[1]
                at = getattr(tx, "at", None)
                # Whom the line was for (when.Said.to) is an attribute, and
                # an attribute does not survive JSON: it is saved beside the
                # voice and the stamp.
                to = getattr(tx, "to", None)
                to_id = getattr(tx, "to_id", None)
                voice = getattr(tx, "voice", None)
                whisper = (voice == "whisper")
                sp_id = None
                kind = None
                if len(item) >= 3:
                    if isinstance(item[2], str):
                        sp_id = item[2]
                    elif isinstance(item[2], dict):
                        sp_id = item[2].get("speaker_id") or item[2].get("cid")
                        if "voice" in item[2]:
                            voice = item[2].get("voice")
                            whisper = (voice == "whisper")
                        elif "whisper" in item[2]:
                            whisper = bool(item[2].get("whisper", False))
                        kind = item[2].get("kind")
                if len(item) >= 4 and isinstance(item[3], bool):
                    whisper = item[3]
                    if whisper and not voice:
                        voice = "whisper"
            else:
                continue

            if not sp_id:
                if sp_name == player_name or sp_name in ("the lord", "You") or (player_id and sp_name == player_id):
                    sp_id = "player"
                elif sp_name == "Narrator":
                    sp_id = "narrator"
                elif sp_name in name_to_cid:
                    sp_id = name_to_cid[sp_name]
                # Each line carries its own voice from when it was said; a past
                # line is never given the talk-level whisper state of the moment
                # of saving.

            if not kind:
                kind = infer_transcript_kind(sp_name, str(tx), sp_id)

            saved_history.append({
                "speaker_name": sp_name,
                "speaker_id": sp_id or "",
                "text": str(tx),
                "at": int(at) if at is not None else None,
                "whisper": bool(whisper),
                "voice": voice,
                "to": to or None,
                "to_id": to_id or None,
                "kind": kind,
            })

        data["history"] = saved_history
        data["character_moods"] = {
            cid: mood for cid, mood in (character_moods or {}).items()
            if cid in parley
        }
        data["is_whispering"] = bool(is_whispering)
        data["player_whispering"] = bool(player_whispering)
        data["parley_stances"] = {
            cid: stance for cid, stance in (parley_stances or {}).items()
            if cid in parley
        }
        data["turns_since_last_speech"] = {
            cid: int(turns) for cid, turns in (turns_since_last_speech or {}).items()
            if cid in parley
        }
        data["parley_poses"] = {
            cid: pose for cid, pose in (parley_poses or {}).items()
            if cid in parley or cid == player_id
        }
        data["parley_entry_reason"] = {
            cid: str(reason) for cid, reason in (parley_entry_reason or {}).items()
            if cid in parley
        }
        # A seeker whose first turn had not come at the save (PLAN_opener N10):
        # what she came with, and that the talk waits on her word.
        data["seek_context"] = {
            cid: dict(ctx) for cid, ctx in (seek_context or {}).items()
            if cid in parley and isinstance(ctx, dict)
        }
        if pending_opener and pending_opener in parley:
            data["pending_opener"] = pending_opener
        # each member's real lines in this talk (the entry reason's one-turn gate)
        data["talk_lines"] = {
            cid: int(n or 0) for cid, n in (talk_lines or {}).items() if cid in parley
        }
        if isinstance(parley_requested_room, dict):
            data["parley_requested_room"] = parley_requested_room

    # HELD POSES (idle_engine.snapshot_holds, once per pair). A hold ends with
    # its scene (main._clear_parley_state), so only a hold whose WHOLE pair
    # belongs to the talk being saved - the lord and the parley's members, in
    # the lord's room - rides here; restore_into brings it back only with
    # that talk, never alone. An old save has no "holds" key and restores none.
    if parley and holds:
        scene = set(parley) | {player_id}
        kept = [h for h in holds
                if isinstance(h, dict) and h.get("partners")
                and all(p in scene for p in h["partners"])
                and h.get("room") == player_room]
        if kept:
            data["holds"] = kept
            # THE WALK THE HOLD CARRIES (bugs-1124 P2: reload mid-walk): the
            # lord's accepted walk-together ({place_id, partner}) rides with
            # the hand-hold it belongs to, and comes back only with it.
            pw = player_walk if isinstance(player_walk, dict) else None
            if (pw and pw.get("place_id") and any(
                    pw.get("partner") in h["partners"] for h in kept)):
                data["player_walk"] = {"place_id": pw["place_id"],
                                       "partner": pw["partner"]}

    # THE HOUR'S OWN STATE (BC B4.5): `intimacy` is {"begun": main.
    # intimacy_begun_with, "rolled": main.bed_rolled_with, "fade": fade_flow.
    # _pending[lord], "npc_finish": fade_flow._npc_finish}. Lost on a reload,
    # the restored bed talk read as an open one (privacy gone), a second
    # coupling could roll a child twice, and a How-far / Withdraw banner
    # vanished. Only what belongs to the saved talk rides here.
    if parley and isinstance(intimacy, dict):
        scene = set(parley) | {player_id}
        kept_i: dict[str, Any] = {}
        begun = sorted(k for k in (intimacy.get("begun") or ())
                       if isinstance(k, str)
                       and all(p in scene for p in k.split("|")))
        rolled = sorted(c for c in (intimacy.get("rolled") or ())
                        if c in scene)
        if begun:
            kept_i["begun"] = begun
        if rolled:
            kept_i["rolled"] = rolled
        fd = intimacy.get("fade")
        if isinstance(fd, dict) and fd.get("partner") in scene:
            kept_i["fade"] = dict(fd)
        nf = {c: list(v) for c, v in (intimacy.get("npc_finish") or {}).items()
              if c in scene and isinstance(v, (list, tuple))}
        if nf:
            kept_i["npc_finish"] = nf
        if kept_i:
            data["intimacy"] = kept_i

    return json.dumps(data, separators=(",", ":"))


def restore_scene_company(raw: Any) -> dict | None:
    """Inflate the GameState column back to a usable dict, or None."""
    if not raw:
        return None
    if isinstance(raw, str):
        try:
            d = json.loads(raw)
        except (json.JSONDecodeError, ValueError):
            return None
    elif isinstance(raw, dict):
        d = raw
    else:
        return None
    if not d or not d.get("room"):
        return None
    return d


def _query_one(conn, query, params=None):
    """Read one row from a Kuzu query, or None.  Uses has_next/get_next
    (Kuzu QueryResult has no fetchone)."""
    res = conn.execute(query, params or {})
    return res.get_next() if res.has_next() else None


# ── one-shot restored_company for the client ────────────────────────────
# Set by restore_into(), read and cleared by pop_restored_company().
_restored_company: dict | None = None
_restored_leads_ie: Any | None = None


def drop_restored_lead(cid: str) -> None:
    """Remove `cid` from `_restored_company['leads']`, clearing `_restored_company`
    when neither a parley nor any live lead remains."""
    global _restored_company, _restored_leads_ie
    if _restored_company is None or not cid:
        return
    leads = _restored_company.get("leads")
    if not leads:
        return
    kept = [e for e in leads if not (isinstance(e, dict) and e.get("cid") == cid)]
    if len(kept) == len(leads):
        return
    if kept:
        _restored_company["leads"] = kept
    else:
        _restored_company.pop("leads", None)
        if not _restored_company.get("parley"):
            _restored_company = None
            _restored_leads_ie = None


def peek_restored_company() -> dict | None:
    """The restored_company payload WITHOUT clearing it. /api/room reads it
    this way: a read that lands before the client has placed the figures
    must not spend it. It is cleared when the restored talk closes
    (main._clear_parley_state), or once restored leads finish."""
    global _restored_company, _restored_leads_ie
    if _restored_company is None:
        return None
    leads = _restored_company.get("leads")
    if leads:
        try:
            ie = _restored_leads_ie
            if ie is None:
                from db import idle_engine as ie
            if hasattr(ie, "player_leaders"):
                live = set(ie.player_leaders() or ())
                kept = [e for e in leads if isinstance(e, dict) and e.get("cid") in live]
                if len(kept) != len(leads):
                    if kept:
                        _restored_company["leads"] = kept
                    else:
                        _restored_company.pop("leads", None)
                        if not _restored_company.get("parley"):
                            _restored_company = None
                            _restored_leads_ie = None
                            return None
        except Exception:
            pass
    return _restored_company


def pop_restored_company() -> dict | None:
    """Return the one-shot restored_company payload (and clear it).

    Shape: {"room": "<room id>", "parley": ["<cid>", ...]}
    Present only on the FIRST /api/room after a boot that restored a parley.
    """
    global _restored_company, _restored_leads_ie
    val = _restored_company
    _restored_company = None
    _restored_leads_ie = None
    return val


def _legacy_addressee_entry(entry: dict, player_id: str | None,
                            player_name: str | None) -> dict:
    """An OLD save filed the lord's addressee INSIDE his line's text, as
    '(to X) the words he typed'. The addressee is now an attribute on the
    line (`when.Said.to`, saved as the entry's "to"), so an entry that has no
    "to" key and is the lord's own is converted here: the prefix comes off
    the text, the label goes into "to". Any other entry is returned as it
    came (a new save, or a line that never carried the prefix)."""
    if "to" in entry:
        return entry
    sp_id = entry.get("speaker_id")
    sp_name = entry.get("speaker_name")
    is_player = (
        sp_id == "player"
        or (player_id and sp_id == player_id)
        or (not sp_id and (sp_name == player_name
                           or sp_name in ("the lord", "You"))))
    if not is_player:
        return entry
    try:
        from db import when as _when
        label, words = _when.split_legacy_addressee(entry.get("text") or "")
    except Exception:
        return entry
    if not label:
        return entry
    return dict(entry, text=words, to=label)


def restore_into(
    conn,
    player_id: str,
    player_room: str,
    character_locations: dict,
    active_parley_members: set,
    turns_since_last_speech: dict,
    idle_engine,
    *,
    session_history: list | None = None,
    character_moods: dict | None = None,
    parley_stances: dict | None = None,
    parley_poses: dict | None = None,
    parley_entry_reason: dict | None = None,
    main_module: Any | None = None,
    parley_votes: dict | None = None,
) -> set[str]:
    """Read scene_company from the DB, validate, seat survivors, return the
    exclusion set (cids that should NOT be moved by _castle_pass).

    A FOLLOWER is not a parley member: follow-restored souls are added to the
    exclusion set (so the rota skips them) but NOT to active_parley_members
    unless they also appear in the saved parley list.

    Everyone in "present" is also seated and excluded so the rota does not
    move them — but they are not parley members or followers.

    When a parley is restored, also restores session_history, character_moods,
    whisper state, stances, poses, and builds restored_company["transcript"].
    Any member who failed validation has their state and history dropped.

    This is the ONE implementation — called both by the boot block in main.py
    and by the probe.
    """
    global _restored_company, _restored_leads_ie
    exclusion: set[str] = set()

    row = _query_one(conn, "MATCH (g:GameState) RETURN g.scene_company")
    sc_raw = row[0] if row else None
    sc = restore_scene_company(sc_raw)
    if not sc or not sc.get("room"):
        return exclusion

    # Room must match the player's current room — stale snapshot restores
    # nobody.
    if sc["room"] != player_room:
        for _h_stale in (sc.get("holds") or []):
            print("[hold] restore dropped: the lord's company is not in "
                  "the room it was saved in")
        return exclusion

    # Collect living character ids.  Done in Python per AGENTS.md (no
    # correlated EXISTS).  coalesce(c.is_dead, false) is the codebase-wide
    # pattern; is_dead is added by death_engine.ensure_schema.
    alive_cids: set[str] = set()
    res = conn.execute(
        "MATCH (c:Character) "
        "WHERE coalesce(c.is_dead, false) = false "
        "RETURN c.id")
    while res.has_next():
        alive_cids.add(res.get_next()[0])

    # Look up the player's name for the follow note's t_name field.
    player_name = "the lord"
    pn_row = _query_one(
        conn,
        "MATCH (c:Character {id: $cid}) RETURN c.name",
        {"cid": player_id})
    if pn_row and pn_row[0]:
        player_name = pn_row[0]

    kept_names: list[str] = []
    named_cids: set[str] = set()
    sc_room = sc["room"]
    parley_cid_set = set(sc.get("parley") or [])
    saved_min = sc.get("saved_min", 0)

    # ── present (all NPCs in the room at save) ──────────────────────────
    for cid in (sc.get("present") or []):
        if cid == player_id or cid not in alive_cids:
            continue
        character_locations[cid] = sc_room
        exclusion.add(cid)
        if cid not in named_cids:
            named_cids.add(cid)
            nm = _query_one(
                conn,
                "MATCH (c:Character {id: $cid}) RETURN c.name",
                {"cid": cid})
            kept_names.append(nm[0] if nm and nm[0] else cid)

    # ── parley members ──────────────────────────────────────────────────
    for cid in (sc.get("parley") or []):
        if cid == player_id or cid not in alive_cids:
            continue
        character_locations[cid] = sc_room
        # Set parley membership directly (not _admit_to_parley: it calls
        # release_hailed into idle_engine which may not be configured yet,
        # resets lull streak, etc.)
        active_parley_members.add(cid)
        saved_turns = (sc.get("turns_since_last_speech") or {}).get(cid)
        turns_since_last_speech[cid] = int(saved_turns) if saved_turns is not None else 0
        exclusion.add(cid)
        if cid not in named_cids:
            named_cids.add(cid)
            nm = _query_one(
                conn,
                "MATCH (c:Character {id: $cid}) RETURN c.name",
                {"cid": cid})
            kept_names.append(nm[0] if nm and nm[0] else cid)
    # ...and the LORD is a member of his own talk. The snapshot leaves him out
    # of `parley` (he is "everyone except the player himself"), so a restored
    # talk came back without him: parley_turn then read him as a PASSIVE
    # listener, and with the whisper restored every line she spoke was masked
    # to "*whispering*" — the words streamed in and vanished when the turn
    # landed (playtest 2026-10-06, a restart mid-whisper in the solar).
    if set(active_parley_members) - {player_id}:
        active_parley_members.add(player_id)

    # ── carried infants stay with any restored carrier (including the player) ──
    try:
        from db import infant_care as _ic_sc
        _carriers_here = ({player_id} if player_id else set()) | set(named_cids)
        for _babe, _car in _ic_sc.all_carried(conn).items():
            if _car in _carriers_here and _babe in alive_cids:
                character_locations[_babe] = sc_room
                exclusion.add(_babe)
    except Exception as _icx:
        print(f"[realm] carried infant restore skipped: {_icx}")

    # ── the council's register ──────────────────────────────────────────
    # A save taken mid-sitting carries the formal register and the votes cast
    # (see snapshot_scene_company). Without them the restored company is a
    # plain parley: no chair, no motion, no division, and every council door
    # 409s. A missing key (an old save, or no sitting) restores nothing.
    fm = sc.get("formal")
    if isinstance(fm, dict) and fm.get("live"):
        try:
            import parley_session as _ps_sc
            if _ps_sc.restore_formal(fm):
                votes_target = parley_votes
                if votes_target is None and main_module and hasattr(
                        main_module, "parley_votes"):
                    votes_target = main_module.parley_votes
                if votes_target is not None:
                    for vcid, vote in (sc.get("parley_votes") or {}).items():
                        if vcid in alive_cids:
                            votes_target[vcid] = str(vote)
                print(f"[realm] the council sits on: register restored "
                      f"({len(fm.get('seated') or ())} seated)")
        except Exception as _fx:
            print(f"[realm] council register not restored: {_fx}")

    # ── follow / arm-in-arm links ───────────────────────────────────────
    # Signature reference: idle_engine._begin_follow (idle_engine.py L5106).
    # Fields set by the builder: t_cid, t_name, is_player, seeker_name,
    # reason, on_lost, stalls, started_min, last_step_min, last_step_tick,
    # started_tick, abreast, max_min — all reproduced below.
    for cid, fdata in (sc.get("follow") or {}).items():
        if cid == player_id or cid not in alive_cids:
            continue
        character_locations[cid] = sc_room
        # Read the follower's real name for seeker_name.
        follower_name = cid
        fn_row = _query_one(
            conn,
            "MATCH (c:Character {id: $cid}) RETURN c.name",
            {"cid": cid})
        if fn_row and fn_row[0]:
            follower_name = fn_row[0]
        # Build the follow note directly (not _begin_follow: it requires
        # locations/roster/events/now_min and runs visibility and distance
        # checks that are meaningless at restore time).
        # An NPC<->NPC arm note (saved with its `t_cid`, see the snapshot)
        # comes back as one, led by its own leader, only while that leader
        # was restored too; otherwise it is dropped (no hold without a talk).
        _lead = fdata.get("t_cid")
        _npc_arm = bool(_lead) and _lead != player_id
        if _npc_arm and (_lead not in alive_cids
                         or _lead not in active_parley_members):
            continue
        idle_engine._note(cid)["follow"] = {
            "t_cid": _lead if _npc_arm else player_id,
            "t_name": (fdata.get("t_name") or "someone") if _npc_arm
                      else player_name,
            "is_player": not _npc_arm,
            "seeker_name": follower_name,
            "reason": "hold" if _npc_arm else "restored",
            "on_lost": "end",
            "stalls": 0,
            "started_min": saved_min,
            "last_step_min": saved_min,
            "last_step_tick": idle_engine._pulse_tick["n"],
            "started_tick": idle_engine._pulse_tick["n"],
            "abreast": bool(fdata.get("abreast")),
            "max_min": 9999,
        }
        exclusion.add(cid)
        # A follower is NOT a parley member unless also in the saved parley
        # list (already handled above).
        if cid in parley_cid_set and cid not in active_parley_members:
            active_parley_members.add(cid)
            saved_turns = (sc.get("turns_since_last_speech") or {}).get(cid)
            turns_since_last_speech[cid] = int(saved_turns) if saved_turns is not None else 0
        if cid not in named_cids:
            named_cids.add(cid)
            kept_names.append(follower_name)

    # ── leads (P3.7, G#35) ──────────────────────────────────────────────
    # Signature reference: idle_engine._begin_lead (dest, dest_name, t_cid,
    # seeker_name, waits, started_min, last_step_min, last_step_tick,
    # started_tick). Validates the soul alive and the destination node
    # existing, seats her in the saved scene, and reports each restored lead
    # in restored_company["leads"] (R-W3 #14).
    restored_leads: list[dict] = []
    saved_leads = sc.get("lead") or {}
    if saved_leads:
        _now_lead = saved_min
        try:
            from db import drama_engine as _de_ld
            _now_lead = _de_ld.now_abs(conn)
        except Exception:
            pass
        for cid, ldata in sorted(saved_leads.items()):
            if cid == player_id or cid not in alive_cids or not isinstance(ldata, dict):
                continue
            dest = ldata.get("dest")
            if not dest:
                continue
            dest_row = _query_one(
                conn,
                "MATCH (l:LocationNode {id: $id}) RETURN l.id, l.name",
                {"id": dest})
            if not dest_row:
                continue
            leader_name = ldata.get("seeker_name") or cid
            ln_row = _query_one(
                conn,
                "MATCH (c:Character {id: $cid}) RETURN c.name",
                {"cid": cid})
            if ln_row and ln_row[0]:
                leader_name = ln_row[0]
            dest_name = ldata.get("dest_name") or (dest_row[1] if dest_row[1] else "")
            character_locations[cid] = sc_room
            if hasattr(idle_engine, "_lord") and isinstance(idle_engine._lord, dict):
                idle_engine._lord["cid"] = player_id
            idle_engine._note(cid)["lead"] = {
                "dest": dest,
                "dest_name": dest_name,
                "t_cid": player_id,
                "seeker_name": leader_name,
                "waits": 0,
                "started_min": _now_lead,
                "last_step_min": _now_lead,
                "last_step_tick": idle_engine._pulse_tick["n"],
                "started_tick": idle_engine._pulse_tick["n"],
            }
            exclusion.add(cid)
            if cid not in named_cids:
                named_cids.add(cid)
                kept_names.append(leader_name)
            restored_leads.append({
                "cid": cid,
                "name": leader_name,
                "dest": {"room_id": dest, "room_name": dest_name},
            })

    if kept_names:
        print(f"[realm] the lord's company kept: "
              f"{', '.join(kept_names)} in {sc_room}")

    # Set the one-shot restored_company if we restored a parley.
    restored_parley = sorted(active_parley_members - {player_id})
    if restored_parley:
        saved_parley_list = sc.get("parley") or []
        dropped_cids = set(saved_parley_list) - active_parley_members
        dropped_names: set[str] = set()
        for dc in dropped_cids:
            d_nm = _query_one(
                conn,
                "MATCH (c:Character {id: $cid}) RETURN c.name",
                {"cid": dc})
            if d_nm and d_nm[0]:
                dropped_names.add(d_nm[0])

        hist_target = session_history
        if hist_target is None and main_module and hasattr(main_module, "session_history"):
            hist_target = main_module.session_history

        moods_target = character_moods
        if moods_target is None and main_module and hasattr(main_module, "character_moods"):
            moods_target = main_module.character_moods

        stances_target = parley_stances
        if stances_target is None and main_module and hasattr(main_module, "parley_stances"):
            stances_target = main_module.parley_stances

        poses_target = parley_poses
        if poses_target is None and main_module and hasattr(main_module, "parley_poses"):
            poses_target = main_module.parley_poses

        reasons_target = parley_entry_reason
        if reasons_target is None and main_module and hasattr(main_module, "parley_entry_reason"):
            reasons_target = main_module.parley_entry_reason

        # 1. Restore character_moods for surviving members
        if moods_target is not None:
            for cid, mood in (sc.get("character_moods") or {}).items():
                if cid in active_parley_members and cid in alive_cids:
                    moods_target[cid] = mood
                    if main_module and hasattr(main_module, "character_mood_at"):
                        main_module.character_mood_at[cid] = saved_min

        # 2. Restore parley_stances for surviving members
        if stances_target is not None:
            for cid, stance in (sc.get("parley_stances") or {}).items():
                if cid in active_parley_members:
                    stances_target[cid] = stance

        # 3. Restore parley_poses for surviving members or player
        if poses_target is not None:
            for cid, pose in (sc.get("parley_poses") or {}).items():
                if cid in active_parley_members or cid == player_id:
                    poses_target[cid] = pose

        # 4. Restore parley_entry_reason for surviving members
        if reasons_target is not None:
            for cid, reason in (sc.get("parley_entry_reason") or {}).items():
                if cid in active_parley_members:
                    reasons_target[cid] = reason

        # 4b. A seeker's first turn still owed (PLAN_opener N10)
        _pending = sc.get("pending_opener")
        if _pending not in active_parley_members:
            _pending = None
        if main_module is not None and hasattr(main_module, "parley_seek_context"):
            for cid, ctx in (sc.get("seek_context") or {}).items():
                if cid in active_parley_members and isinstance(ctx, dict):
                    ctx = dict(ctx)
                    # her held first line (main.parley_held_words, review N2/C1)
                    if "word_held" in ctx and hasattr(main_module, "parley_held_words"):
                        main_module.parley_held_words[cid] = {
                            "text": ctx.pop("word_held"), "name": ctx.pop("held_name", None),
                            "word_ids": list(ctx.get("word_ids") or ()),
                            # it ended the talk: still closed when shown (round 3)
                            **({"ends_talk": getattr(main_module, "parley_epoch", 0)}
                               if ctx.pop("held_ends_talk", False) else {})}
                    main_module.parley_seek_context[cid] = ctx
            main_module.parley_pending_opener = _pending
        if main_module is not None and hasattr(main_module, "parley_talk_lines"):
            for cid, n in (sc.get("talk_lines") or {}).items():
                if cid in active_parley_members:
                    main_module.parley_talk_lines[cid] = int(n or 0)
        # Her first word was WRITTEN, held for her walk-up's end, at the save:
        # it is in the transcript below, so the client shows it and says so
        # (/api/parley/opener_shown) rather than asking her again.
        _written = bool(_pending and "word_held" in (
            (sc.get("seek_context") or {}).get(_pending) or {}))

        # 5. Restore whisper flags and requested room on main_module
        if main_module is not None:
            if hasattr(main_module, "is_whispering"):
                main_module.is_whispering = bool(sc.get("is_whispering", False))
            if hasattr(main_module, "player_whispering"):
                main_module.player_whispering = bool(sc.get("player_whispering", False))
            if hasattr(main_module, "parley_requested_room") and sc.get("parley_requested_room"):
                main_module.parley_requested_room = sc["parley_requested_room"]

        # 6. Filter history and restore into session_history
        raw_hist = sc.get("history") or []
        surviving_hist: list[dict] = []
        for entry in raw_hist:
            if isinstance(entry, dict):
                sp_id = entry.get("speaker_id")
                sp_name = entry.get("speaker_name")
                if sp_id and sp_id in dropped_cids:
                    continue
                if not sp_id and sp_name and sp_name in dropped_names:
                    continue
                surviving_hist.append(_legacy_addressee_entry(
                    entry, player_id, player_name))
            elif isinstance(entry, (tuple, list)) and len(entry) >= 2:
                sp_name = entry[0]
                sp_id = entry[2] if len(entry) >= 3 and isinstance(entry[2], str) else None
                if sp_id and sp_id in dropped_cids:
                    continue
                if sp_name in dropped_names:
                    continue
                _v = getattr(entry[1], "voice", None)
                surviving_hist.append({
                    "speaker_name": sp_name,
                    "speaker_id": sp_id or "",
                    "text": str(entry[1]),
                    "at": getattr(entry[1], "at", None),
                    "voice": _v,
                    "to": getattr(entry[1], "to", None),
                    "to_id": getattr(entry[1], "to_id", None),
                    "whisper": _v == "whisper",
                })

        if hist_target is not None:
            hist_target.clear()
            try:
                from db import when as _when
                for e in surviving_hist:
                    line_voice = e.get("voice") or ("whisper" if e.get("whisper") else None)
                    line_tx = _when.said(e["text"], e.get("at"), voice=line_voice,
                                         to=e.get("to"), to_id=e.get("to_id"))
                    hist_target.append((e["speaker_name"], line_tx))
            except Exception:
                for e in surviving_hist:
                    hist_target.append((e["speaker_name"], e["text"]))

        # 7. Build client contract transcript for restored_company
        name_to_cid = {player_name: "player"}
        for cid in active_parley_members:
            if cid != player_id:
                cn_row = _query_one(conn, "MATCH (c:Character {id: $cid}) RETURN c.name", {"cid": cid})
                if cn_row and cn_row[0]:
                    name_to_cid[cn_row[0]] = cid

        transcript = build_restored_transcript(
            surviving_hist,
            player_id=player_id,
            player_name=player_name,
            name_to_cid=name_to_cid,
        )

        _restored_company = {
            "room": sc_room,
            "parley": restored_parley,
            "transcript": transcript,
            # the client reopens the box and asks her first word again
            **({"pending_opener": _pending} if _pending else {}),
            **({"opener_written": True} if _written else {}),
            # ...and it ended the talk: shown, then the box ends (round 3)
            **({"ended": True} if _written and (
                (sc.get("seek_context") or {}).get(_pending) or {}).get("held_ends_talk")
               else {}),
            **({"leads": restored_leads} if restored_leads else {}),
        }
        _restored_leads_ie = idle_engine if restored_leads else None
    elif restored_leads:
        _restored_company = {
            "room": sc_room,
            "parley": [],
            "transcript": [],
            "leads": restored_leads,
        }
        _restored_leads_ie = idle_engine

    # ── held poses ──────────────────────────────────────────────────────
    # A hold rode the snapshot with the talk it belonged to; it comes back
    # only if that talk did (every partner in the restored company), the
    # pair are alive and in the room they were held in, the verb is still a
    # legal bind and its shape still allowed. Else it is dropped with a
    # `[hold] restore dropped: <reason>` print (idle_engine.restore_holds).
    saved_holds = sc.get("holds")
    if saved_holds:
        try:
            _now_h = saved_min
            try:
                from db import drama_engine as _de_h
                _now_h = _de_h.now_abs(conn)
            except Exception:
                pass
            _loc_h = dict(character_locations)
            _loc_h[player_id] = player_room
            idle_engine.restore_holds(
                conn, saved_holds, now_min=_now_h, locations=_loc_h,
                scene=set(active_parley_members) | {player_id},
                alive=alive_cids | {player_id})
            # The walk the restored hold carries (bugs-1124 P2) - only while
            # that hold came back: player_walk() lapses with its hold anyway.
            _pw = sc.get("player_walk") or {}
            if (_pw.get("place_id") and _pw.get("partner") in
                    idle_engine.walking_hold_partners(player_id)):
                idle_engine.set_player_walk(player_id, _pw["place_id"],
                                            _pw["partner"])
        except Exception as _hx:
            print(f"[hold] restore skipped: {_hx}")

    # ── the hour's own state (BC B4.5) ──────────────────────────────────
    # Back only with the talk it belonged to: the privacy and once-per-talk
    # conception sets, the NPC man's own finish, and a How-far / Withdraw
    # banner still waiting - re-offered to the client (restored_company.
    # fade_choice) only while its hold came back too. A Lie-together put to
    # her and not yet answered ("asking") is not restored: her turn is gone.
    si = sc.get("intimacy") or {}
    if isinstance(si, dict) and si and (set(active_parley_members)
                                        - {player_id}):
        scene_i = set(active_parley_members) | {player_id}
        try:
            if main_module is not None:
                for k in si.get("begun") or ():
                    if all(p in scene_i for p in str(k).split("|")):
                        main_module.intimacy_begun_with.add(str(k))
                for c in si.get("rolled") or ():
                    if c in scene_i:
                        main_module.bed_rolled_with.add(c)
            from db import fade_flow as _ff_sc
            for c, v in (si.get("npc_finish") or {}).items():
                if c in scene_i and isinstance(v, list) and len(v) == 2:
                    _ff_sc._npc_finish[c] = (str(v[0]), int(v[1]))
            fd = si.get("fade")
            nid = fd.get("partner") if isinstance(fd, dict) else None
            if (nid in scene_i and fd.get("stage") in ("finish", "how_far")
                    and _ff_sc._held(player_id, nid)):
                _ff_sc._pending[player_id] = {"partner": nid,
                                              "stage": fd["stage"]}
                ch = _ff_sc._char(conn, nid)
                nm = _ff_sc.label_of(main_module, player_id, nid,
                                     ch["name"], ch["roles"])
                if _restored_company is not None:
                    _restored_company["fade_choice"] = (
                        _ff_sc.choice_payload(nid, nm)
                        if fd["stage"] == "finish"
                        else _ff_sc.how_far_payload(nid, nm))
        except Exception as _ix:
            print(f"[fade] the hour's state was not restored: {_ix}")

    # Clear the snapshot so a second boot does not double-restore.
    try:
        conn.execute(
            "MATCH (g:GameState) SET g.scene_company = $v",
            {"v": ""})
    except Exception:
        pass

    return exclusion
