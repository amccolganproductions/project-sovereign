# Souls who speak when they come — plan (2026-09-06)

The user's rule for this epic, in his words: *canned lines go against the spirit of this game.*
Anyone who walks up to the lord, or steps into his talk, does it WITH WORDS the model wrote for
them and WITH A REASON they can name. And when a talk ends, the soul gets her turn at the idle
engine next — but may not come straight back to the lord.

What the logs and the investigation established (Earth, 2026-09-05/06):

- A walk-up's `opening` rides an EventNode beat → `GET /api/room` `entry_event.speech` → the
  client bubbles it and files it as the first line of the box (`InteriorTier.ts` handleEntryEvent).
  Three sites hand that beat a CANNED string instead of a written one: `ACCOST_OPENERS`
  (`idle_engine.py` ~3202, used ~3350), the understudy's seek line (~2013), the default in
  `_stage_arrival` (~2709). Valet and courier lines (`valet_engine.py`, `post_engine.py`) are
  scripted duty lines and are OUT of this epic.
- `accost_on_entry` runs ON THE `/api/room` REQUEST THREAD (main.py ~14043). It must never wait
  on the LLM ("rooms take minutes" was exactly a blocking LLM on that path).
- A seeker who arrives mid-parley KNOCKS: `_knock_if_parley` drops the opening and adds the cid
  to `pending_join_requests`. **The modern client never calls `/api/parley/allow_join`** — the
  knock is a dead door, and worse, a pending cid is MUTED in the bid round (main.py ~4853).
- Other silent doors: `_absorb_active_leaders_into_parley` (main.py ~6305); the NPC's own
  `[invite X]` bracket (parley_turn.py ~1107, `how: "invited"`, no line); the interrupted-pair
  seeding (main.py ~15005) which puts the partner in the MUTING pending set.
- The one door that enters WITH a line is the directed-line path of `/api/parley/interject`
  (main.py ~17135-17226) fed by `door_engine.queue_directed_line` — the client already renders
  its `turn` + `roster_events`. That is the template.
- After a talk: `on_parley_exit(boost=True)` fronts the queue (once per game hour, 20 s real
  hold for the memory to land) and sets `no_seek_lord_until = now + 60`. Settle, farewell and
  interject closes pass `boost=False`. `no_seek_lord_until` blocks seek/follow of the lord and
  knocks — NOT accosts. The decide prompt reads recent memories but is never told "you have
  just come from a talk".

## Phase 1 — the opener writer, delivered late (idle_engine.py, main.py, InteriorTier.ts)

The user's rule (2026-09-06): **the walk-up starts at once — the beat, the walk over, the box
opening — and the model's line prints when it is ready.** Nothing waits on the LLM.

1. New `_write_opening(conn, client, ctx, why, player_id)` — a small KV-split call in the shape
   of `_decide_reply_llm`. **The prompt text is Claude's** (dispatch gets a stub returning None
   and the exact call shape; Claude fills the words). Inputs: name, station, nature, how the
   soul knows the lord (masked label when unknown — `name_knowledge.perceived_player`), the
   regard words toward him, goals, the 3 most recent memories (`_recent_memories`), `why`
   (a plain sentence from the caller: "you crossed the hall to greet him" / "you sought him out
   because <intent reasoning>"), the hour. Output JSON `{"opening": str}`; cap 220 chars;
   strip narration/brackets; return None on any failure.
2. `_stage_arrival` with an empty `decision["opening"]`: stage the beat exactly as today but
   with NO speech, and queue the writer on `tick_engine.queue_background()` (the reviewer's
   decision — the pump runs ON the `/api/idle/pulse` request thread under `_PUMP_LOCK`, and
   commit 7bf88a0's guard at ~2729 records the 17.4 s stall a synchronous LLM call there
   caused; `_stage_arrival` stays LLM-free). The job calls `_write_opening` and stores
   `_note(cid)["opening_line"] = {"text", "real": monotonic}` (None text on failure). The
   writer loads the soul's sheet, regard and memories ITSELF from `conn` given the cid; the
   caller supplies only `why`. `_finish_found` (~3447) therefore passes `why=s.get("why")` —
   hunts from lost follows (~3750, ~3814), dates (~5939) and the understudy all arrive with
   `opening=None` today and go through this path. **No
   canned fallback remains**: delete the default at ~2709; the understudy (~2013) sends
   `"opening": None`.
3. Delivery. New `GET /api/approach/opening/{cid}`: returns `{"ready": false}` while the thread
   runs; when the line is stored it POPS it, files it into `session_history` /
   `witnessed_history` exactly as `/api/room` files `entry_event.speech` today (main.py
   ~13770-13887 — factor that filing into one helper both paths call), and returns
   `{"ready": true, "speech": str|null}`. A line older than 60 s real, or arriving after the
   box closed, is dropped (`ready: true, speech: null`).
4. Client (`InteriorTier.ts` handleEntryEvent/finishEntryEvent): when an entry event carries no
   speech, after the walk-up finishes poll the endpoint every 1 s for up to 20 s; on
   `speech` bubble it and add it as the first dialogue line exactly as a carried speech is
   shown today; on null or timeout show nothing more (the lord speaks first).
5. Seekers whose decide prompt wrote an `opening` keep today's synchronous path untouched.

## Phase 2 — the accost with no canned line (idle_engine.py, valet_probe.py)

1. `accost_on_entry` keeps the die, the weights, the pick and its `_stage_arrival` call, but
   passes `"opening": None` — Phase 1 stages the walk-up at once and writes the line late.
   `ACCOST_OPENERS` is deleted.
2. Candidates skip anyone whose `no_seek_lord_until` is in the future (the post-talk gate
   reaches accosts — the user's "block them from immediately talking to the player again").
3. `valet_probe.py` asserts on the accost's spoken line — update it to assert the staged beat
   and the pending `opening_line` note.

## Phase 3 — joining with words (main.py, idle_engine.py, parley_turn.py, door_engine.py)

1. **Entry reason**: `_admit_to_parley(cid, why=None)` records `parley_entry_reason[cid]` (a
   short plain phrase: "the lord called you into the talk", "you came to him with a word",
   "you were leading him somewhere when this talk began", "<name> called you in", "you spoke
   up"). Both it and `parley_bystander_note` are cleared in `_clear_parley_state` AND at every
   parley initiation site that does not call it (`initiate_parley_endpoint` ~15122,
   `respond_to_parley_invitation` ~15051, `council_session` ~11601, `arrival_parley` ~13807).
   Read by the bid card (ACTIVE souls: one line "Why you are in this talk: …") and by the
   speaker's dialogue prompt IN THE VOLATILE USER MESSAGE next to `joiner_note` (main.py
   ~5251-5256) for their first line — never in `system_extra`, which is the cached prefix.
   **Wording is Claude's.**
2. **The knock becomes an entrance with words.** `_knock_if_parley(cid, player_id, opening,
   shown_name, room)`: if an opening exists, `door_engine.queue_directed_line(cid, shown_name,
   opening, play_id=None, join_cid=cid, room=room, kind="knock")`; if none, `_thwart` ("he is in
   talk; another hour"). `door_engine._directed` becomes a `deque(maxlen=5)` (reviewer: the
   single slot lost the first of two knockers); `queue_directed_line` gains `kind`
   ("page"|"knock"), `pop_directed_line` pops the oldest unexpired, `directed_waiting` scans.
   The interject's directed path reads `kind` to pick role/motive/action ("visitor" / "came
   with a word" / "*comes up, with a word for you.*") and admits with `why="you came to him
   with a word"`. `pending_join_requests` is no longer written by anyone. The dead
   "PENDING JOIN REQUESTS / approve_join" block in the DIALOGUE prompt (main.py ~4853-4871) is
   deleted; the bid-round mute in `parley_turn.py` ~345-361 stays (it covers in-flight passive
   joiners, which `parley_turn` ~756 still writes). Client: in `parley.ts` `probeInterject`,
   `applyRoster` runs BEFORE `sayTurn` when `roster_events` carries a join, so the rail shows
   the newcomer and the join narration precedes their words.
3. **NPC `[invite X]`** (parley_turn ~1107 admits; the inviter's line is appended at ~2522):
   record `invited_cid` on `sess` at 1107 and set `main._invite_engage = {cid, history_len:
   len(sess.history)}` immediately AFTER the append at ~2522 (reviewer: set at 1107 it is off
   by one and `post_chat_turn` drops it). Entry reason "<inviter> called you in".
4. **Absorbed leader**: `_admit_to_parley(_lc, why="you were leading him somewhere when this
   talk began")` — no line (request thread), but the reason reaches the card.
5. **Interrupted pair** (~15005): stop writing `pending_join_requests`. The partner is a
   bystander with a card note "the lord broke in on your talk with <X>" (`parley_bystander_note`,
   same lifetime as the reason dict).

## Phase 4 — after the talk (idle_engine.py, main.py)

1. Settle (~16325), farewell (~16494) and interject (~17361) closes call `on_parley_exit`
   WITH the boost — every soul gets her turn (the user's decision; the once-per-game-hour gap
   gate stays as the flood guard, and `boost=False` keeps its semantics so `approach_probe`
   ~125-131 still holds). `no_seek_lord_until` becomes **now + 30** game minutes (the user's
   number, 2026-09-06; it was 60), and Phase 2 extends that gate to accosts.
2. `on_parley_exit(cid, now_min, boost=True, how=None, with_label=None)` records
   `_note(cid)["last_parley"] = {"min": now_min, "how": how, "with": with_label}`, pruned
   once 30 game minutes old; the decide ctx renders it as `just_came_from_a_talk` ("with the
   lord; it ended when …"). **Wording is Claude's.** ALL seven callers pass `how` and
   `with_label`: `/api/parley/leave` (~15367, "the lord took his leave"), player walk-off
   (~7077) and leavers left behind (~7028, "the lord walked off"), NPC walk-out
   (`parley_turn.py` ~2291, "you walked out"), council excuse (~15316, "you were excused"),
   settle ("the talk ran out"), farewell ("someone bid farewell"), interject close.
3. The 20 s real hold is replaced by tracking: `close_scene_memories` reflects souls one after
   another in ONE background thread, so the third soul's memory lands 30-45 s later than the
   hold. `main._memories_inflight` (a set of cids, added when `_reflect` starts a soul,
   discarded when its memory is written or fails) is read by the pump's eligibility check —
   a soul in it waits, with a 60 s real timeout fallback.

## Gates

- Probes: `valet_probe`, `door_probe`, `approach_probe`, `intent_probe`, `talk_scene_probe`
  against the baseline. `game` typecheck (client changes: `InteriorTier.ts` poll, `parley.ts` ordering).
- HTTP scenario: the existing invite scenario (scratchpad) plus one that stages a walk-up with
  `opening=None` and asserts the beat carries a written line, and one that stages an arrival
  mid-parley and asserts the interject returns the joiner's line.
- Live-smoke by the user: the accost, the knock, the NPC invite, the after-talk turn.

## Dispatch (file ownership — concurrent agents never share a file)

- **Opus A** — `backend/db/idle_engine.py`, `backend/db/valet_probe.py`, `backend/db/approach_probe.py`:
  Phase 1 items 1-2 and 5 (writer STUB returning None + the async queue + notes + `_finish_found`),
  Phase 2, Phase 3 item 2's `_knock_if_parley` half, Phase 4 idle side (30 min, `how`/`with_label`,
  `last_parley` note + prune, `_memories_inflight` eligibility read, no accost inside the gate).
- **Opus C** — `backend/main.py`, `backend/parley_turn.py`, `backend/db/door_engine.py`:
  Phase 1 item 3 (endpoint + filing helper), Phase 3 items 1-5 minus the idle half, Phase 4
  call sites + `_memories_inflight` writes.
- **Gemini B1** — `game/src/tiers/InteriorTier.ts` (Phase 1 item 4). **Gemini B2** —
  `game/src/core/parley.ts` (the `probeInterject` ordering).
- **Claude** — the four prompt texts, the audit, typecheck, probes, scenario, merge.
