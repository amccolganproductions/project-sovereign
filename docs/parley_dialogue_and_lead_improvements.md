# Parley Dialogue, Thoughts & Lead Improvements (2026-10-02)

A comprehensive record of the dialogue engine, parley lead handling, and prompt enhancements implemented during this session.

---

## 1. Short-Term Thought Memory (3-4 Turns)

### Background & Motivation
The local dialogue LLM outputs rich, nuanced internal monologues in the `"thought"` field. Previously, these thoughts were only used for the immediate turn and immediately discarded. As a result, characters had no short-term continuity of their own internal reasoning or emotional trajectory.

### Architecture & Implementation
1. **Session-Level Storage ([`backend/parley_session.py`](file:///c:/Users/afoot/Documents/Project%20Sovereign/backend/parley_session.py)):**
   - Added `self.character_thoughts = {}` (`cid -> list[str]`) to `NpcParley` and `PlayerParley`.
   - Automatically isolated per parley session and cleared at scene close.
2. **Metadata Retention on Spoken Lines ([`backend/db/when.py`](file:///c:/Users/afoot/Documents/Project%20Sovereign/backend/db/when.py)):**
   - Extended `Said(str)` class to support `.thought` and `.speaker_id` attributes.
   - Updated `__reduce__` to `(Said, (str(self), self.at, self.voice, self.thought, self.speaker_id))` to preserve full backwards compatibility with default parameter values.
   - Added accessor functions `thought_of(text)` and `speaker_id_of(text)`.
   - Updated `when.said(...)` and `when.carry(...)` to preserve thought and speaker ID metadata.
3. **Turn Recording ([`backend/parley_turn.py`](file:///c:/Users/afoot/Documents/Project%20Sovereign/backend/parley_turn.py)):**
   - When stamping the winning turn into parley history (`sess.history`), the winner's thought and speaker ID are stamped directly onto the line using `when.said()`.
4. **Paired Prompt Context ([`backend/main.py`](file:///c:/Users/afoot/Documents/Project%20Sovereign/backend/main.py)):**
   - Implemented `format_recent_exchanges(hist, npc, max_turns=3)`.
   - Formats the last 3 turns of the conversation at the prompt tail, directly pairing the character's own private thoughts with their spoken dialogue and actions:
     ```text
     THE LAST EXCHANGES (what passed between you and what YOU were thinking — your turn answers this):
     - Lucy of Westmarch (you):
         [Your private thought]: He seeks privacy, but not here in the gallery...
         [What you said & did]: <whisper> Not here, Odo... <whisper>
     - Count Odo of Westmarch:
         "No. there's no time. It's here or never, Lucy."
     ```
   - Private thoughts of other characters are strictly omitted to maintain memory isolation.

---

## 2. Parser Fallback Fix ("Looks away.")

### Problem
A sudden regression caused characters to stop thinking (empty thought bubbles) and replaced their stage direction with `"Looks away."` across successive sessions.

### Root Cause
In `backend/main.py`, a typo `if th:` (referencing an undefined variable instead of `thought`) threw `NameError`. Because this line was inside the `try:` block of `run_dialogue_generation`, the exception was caught by `except Exception as e:` which defaulted:
- `action = "Looks away."`
- `thought = ""` (wiped)

### Fix Applied
1. Corrected variable reference to `if thought:` in [`backend/main.py`](file:///c:/Users/afoot/Documents/Project%20Sovereign/backend/main.py).
2. Wrapped `record_character_thought` and `format_recent_exchanges` in internal `try...except` blocks with defensive item unpacking. Auxiliary logging or formatting errors can never bubble up to trigger the emergency parser fallback.
3. Verified clean pass across `backend/db/run_probes.py --probe parley_session_probe` (22/22 passed).

---

## 3. Stage Direction / Beat Sanitization (Leading `<`)

### Problem
The model occasionally emits stage directions / beats with stray opening delimiters (e.g. `"beat": "<Lucy breaks the kiss with a sharp, needy gasp..."`), which surfaced verbatim in the UI as `<Lucy breaks the kiss...`.

### Root Cause
- The backend `structured_hygiene` parser only stripped square brackets (`[...]`) and asterisks (`*...*`).
- The angle-bracket regex (`_VOICE_TAG_RE`) was only applied to `speech` to catch `<whisper>` tags, never to `beat`.
- The frontend `cleanSpeech` function only stripped square brackets and quotes.

### Fix Applied
1. **Backend ([`backend/dialogue_actions.py`](file:///c:/Users/afoot/Documents/Project%20Sovereign/backend/dialogue_actions.py)):**
   - Updated `structured_hygiene` to strip XML/HTML tags (`<[^>]*>`), leading angle brackets (`^<+\s*`), and trailing angle brackets (`\s*>+$`) from both `speech` and `beat`.
2. **Frontend ([`game/src/core/parley.ts`](file:///c:/Users/afoot/Documents/Project%20Sovereign/game/src/core/parley.ts) & [`game/src/sim/speech.ts`](file:///c:/Users/afoot/Documents/Project%20Sovereign/game/src/sim/speech.ts)):**
   - Added regex stripping of leading `^<+\s*` and trailing `\s*>+$` in `parley.ts` (`beatSrc`) and `cleanSpeech`.

---

## 4. Lead Decline Desync & Parley Freeze Fix

### Problem
When an NPC offered a lead (`goto: Lucy's Chamber`), declining the walk by picking "Keep your own feet" caused the NPC to walk away in the backend, but in the client:
- The parley dialog remained open.
- The NPC's 3D avatar stayed frozen at the table.
- When the player typed into the box, the backend saw 0 NPCs in the room (`target=absent present=0`) and returned lulls (`*A silence falls; no one takes it up.*`).

### Root Cause
- In `game/src/core/parley.ts`, the decline handler checked `if (ended) { scheduleClose(); }`.
- Because the NPC proposed leading the player somewhere, the NPC had not flagged `leave_room: true`, so `ended` was `false`.
- The parley window never closed, keeping the scene entities anchored. Meanwhile, the backend scheduled a solo walk for the NPC on the idle clock ticks.

### Fix Applied
- In [`game/src/core/parley.ts`](file:///c:/Users/afoot/Documents/Project%20Sovereign/game/src/core/parley.ts), updated the `Keep your own feet` handler:
  - If no other participants remain in the talk, it now narrates:
    - `(${lr.name} sets off alone.)`
    - `(The conversation draws to a close.)`
  - Calls `scheduleClose()`, cleanly ending the parley, unfreezing 3D avatar meshes, and allowing the NPC to physically walk to their destination.
- In [`backend/main.py`](file:///c:/Users/afoot/Documents/Project%20Sovereign/backend/main.py), updated `lead_decline` to discard the departing NPC from `active_parley_members`.

---

## 5. "Request Them to Stay" Option

### Feature
Added a dedicated third option when an NPC proposes a walk, allowing the player to ask the NPC to stay where they are instead of choosing between following them or letting them leave alone.

### Options Presented
1. `Go with [Name] to the [Room]` (arms follow token, begins guided journey)
2. `Keep your own feet` (declines walk, NPC sets off alone, parley draws to a close)
3. `Request [Name] to stay` (cancels walk, NPC stays in the room, conversation continues)

### Implementation
1. **Backend ([`backend/main.py`](file:///c:/Users/afoot/Documents/Project%20Sovereign/backend/main.py)):**
   - Created `@app.post("/api/lead/stay/{cid}")`:
     - Ends any active player lead via `idle_engine._end_lead`.
     - Clears `parley_deferred_walks[cid]` and `idle_engine._note(cid)["lead_offer"]` / `["goto"]`.
     - Stamped narrator entry into `session_history`: `*[Player] asks [Name] to stay.*` so the LLM is directly informed of the request on its next turn.
2. **Frontend API ([`game/src/net/BackendAPI.ts`](file:///c:/Users/afoot/Documents/Project%20Sovereign/game/src/net/BackendAPI.ts)):**
   - Added `leadStay(cid: string): Promise<{ stay: boolean }>` posting to `/api/lead/stay/${cid}`.
3. **Parley UI ([`game/src/core/parley.ts`](file:///c:/Users/afoot/Documents/Project%20Sovereign/game/src/core/parley.ts)):**
   - Added `Request ${lr.name} to stay` chip to `offerLead`.
   - On pick: calls `api.leadStay(lr.cid)`, clears chips, and narrates:
     > `(You ask ${lr.name} to stay; the conversation continues.)`
   - Keeps the parley open so the player can continue talking immediately in the current room.
