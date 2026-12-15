# Scene queue — a deferral that DELAYS, never re-decides (2026-10-17)

## Intent (the user's words)

> "One of the things I didn't like about deferrals before was that when they got their turn again,
> they often changed their minds and did something else. What I would like a deferral to be is to
> simply delay the action. When the other conversation ends, this action then proceeds, no asking
> the LLM again what it wants to do."

The keep holds ONE background scene at a time (`npc_scene._scene`, `npc_scene.py:455`; the local
model writes every line, and a second concurrent scene would slow the player's own talk). When a
soul chooses a social act while that slot is busy, the act is QUEUED exactly as decided — partner,
opening line, tone, reason — and opens when the slot frees, with NO new LLM decision.

This replaces both earlier behaviours:
- the old deferral (`urge` bump + `next_after = now + 5` + round refund) re-offered the soul a
  fresh LLM turn, which is why they changed their minds;
- today's switch-off (`DEFER_BUSY_SCENES = False`, commit f4580aa) loses the moment entirely
  (`brood` / `seek:found-busy`).

## User decisions (2026-10-17, asked and answered)

1. **While waiting, the soul STAYS PUT** — not moved by the rota/castle pass, offered no league
   turn. The player's orders, summons and talk still reach them, and END the wait.
2. **Target gone when the slot frees → GO FIND THEM**: the queued act becomes a search
   (`_begin_search`) that carries the original opening, tone and reason, so `_finish_found`
   opens the same scene on arrival. Still no new LLM decision.
3. **Expiry: 60 game minutes** from the FIRST queueing (a re-queue after a search keeps the
   original clock). Expired → dropped, with a log line and a plan note.
4. **Only the seeker waits.** The target is not reserved; they live their life.

## The sites (exactly these four kinds; nothing else changes)

All in `backend/db/idle_engine.py` (line numbers as of f4580aa):

| kind | where | busy branch today |
|---|---|---|
| talk / meet | `_execute`, `elif intent == "talk"` ~10128 (`live()`) and ~10151 (`open_scene` False) | `applied = "talk:deferred"` gated by `DEFER_BUSY_SCENES` |
| flirt | `_execute`, `elif intent == "flirt"` ~10222 and ~10241 | `applied = "flirt:deferred"` gated |
| proposition | `_propose_intimacy` `_defer()` ~5877 | `"talk:deferred"` gated |
| seek found | `_finish_found` ~6283–6320 | `seek:found-busy` / `seek:found-deferred` |

OUT OF SCOPE — do not touch: the `"deferred"` at ~9809 (a soul mid-sentence in the LORD'S OWN
parley keeps her turn — a different guard), `door:deferred` (door_engine, the visitor's own
choice), the romance `defer_pair`/`defer_date` (courtship arcs), the parley_session
`defer_while_parley` (enrichment jobs).

## Design

### Record

`_note(cid)["pending_scene"]`, live-only like every `_notes` field (lost on restart — accepted):

```
{"kind": "talk" | "meet" | "flirt" | "proposition" | "found",
 "t_cid": ..., "t_name": ..., "room": <seeker's room when decided>,
 "opening": decision.get("opening") / s.get("opening"),
 "reason": <the reason string the site passes to open_scene>,
 "tone": <the tone the site passes>,
 "first_queued_min": now_min (kept across re-queues), "seq": <monotonic int, FIFO>,
 ...any kind-specific field the site's success path needs (e.g. `meet`)}
```

### Queueing at the four sites

When busy (either `npc_scene.live()` truthy, or `open_scene` returned False WITH `live()` truthy —
an `open_scene` False with `live()` None is the existing mute/no-voice path and is unchanged):

- write `pending_scene`; `applied` = a NEW label per kind: `talk:queued`, `flirt:queued`,
  `seek_intimacy:queued`, `seek:found-queued`;
- these labels join everywhere the `*:deferred` labels are treated as "happened NOT AT ALL yet":
  no act memory (~10865), no cooldown overwrite (~11040), counted as a failed outcome for goals
  (~11091), round refund (`_DEFERRED_APPLIED` ~12911);
- log: the normal `[actor] ... -> talk:queued` plus `[queue] {name} waits to speak with {t_name}
  ({n} in line)`.

`DEFER_BUSY_SCENES` stays the switch, with new meaning: **True = queue (this design)**, False =
the moment is lost (today's behaviour). Default becomes **True**. The old +5-retry code is
DELETED (one behaviour per switch state, no third path).

### Waiting = exempt, like a searcher

`active_waiters()` = cids whose note has `pending_scene`. Union it into the same exemption sets
`active_searchers()` feeds:
- `tick_engine.py` ~932 and ~1766 (`searching = active_searchers() | ...`) — the castle pass
  does not move them;
- the league's exclusion of searchers (wherever `active_searchers()` keeps a soul out of the LLM
  league — find it) — no fresh decision while waiting;
- the valet shadow's skip set, if it does not already receive `searching`.

### Ending a wait early (the player outranks the queue)

The wait is dropped (log `[queue] {name}'s wait ends: <why>`, no plan note) when:
- the seeker is admitted to the player's parley — `_admit_to_parley` is THE one door in;
- the seeker receives a live order from anyone but herself (a lord's/council's `give_order`) —
  check at the castle pass before the exemption is applied, so the order can move her that pass;
- an errand/summons engages her (the errand lane already owns an engaged soul's feet — make sure
  the waiter set does not shadow it);
- she joins or is pulled into another scene;
- she dies, sleeps, or leaves the fort.

### The drain — when the slot frees

Once per idle pump/pulse, at the point where background scenes advance (find the single place —
NOT a close hook, so no exit path of npc_scene can be missed): if `npc_scene.live()` is falsy and
any `pending_scene` exists, take them in `seq` order:

1. expired (`now - first_queued_min > 60`) → drop + plan note "I meant to speak with {t} but the
   moment never came." Continue.
2. seeker no longer valid (see "ending a wait") → drop. Continue.
3. target dead / gone from the realm → drop. Continue.
4. target in the player's parley or in a scene → leave it queued (waits on; expiry still runs).
   Continue to the next entry.
5. target in the seeker's room → OPEN via the SAME helper the decision site uses (refactor each
   site's success block into a helper so every side effect is identical: talk's
   `stranger_talk_min` for a meet, flirt's `flirt:scene` bookkeeping, the proposition's
   `_send_out_for_pair` and doing-line, found's tone/opening/why). If it opens: pop the record,
   STOP the drain (one scene per freed slot). If `open_scene` fails for a non-busy reason
   (mute/enrichment): drop with the site's own existing honest outcome.
6. target elsewhere → pop the record and `_begin_search` toward them with the record's opening,
   tone and reason; the search's `_finish_found` re-queues with the ORIGINAL `first_queued_min`
   if the keep is busy again on arrival. Does not consume the slot; continue.

The drain makes NO LLM call. A probe pins this.

## Player's eye

- They see a soul standing near another, waiting, while a scene plays elsewhere; when it ends,
  the waiting soul walks up/speaks with the line they chose. If the player talks to the waiter or
  orders them, they respond to the player and the queued scene is abandoned — never resumed later
  behind the player's back.
- Doing it twice: a soul already waiting cannot queue a second act (they get no league turn).
- A soul queued to talk to someone who then enters the PLAYER's parley waits (rule 4), and the
  60-minute expiry bounds it.
- The player's own talk never waits on the queue: the queue only governs the background slot.

## Probes

- NEW `backend/db/scene_queue_probe.py`: busy keep → each of the four kinds queues with the
  right label and record; no league turn while waiting; castle pass does not move a waiter; drain
  on a free slot opens the SAME opening/tone with `_decide_llm` monkeypatched to raise (no model
  call); one scene per free slot, FIFO; target moved → search carrying the opening, then re-queue
  keeps `first_queued_min`; expiry drop + plan note; lord's order ends the wait and moves her;
  parley admission ends the wait.
- UPDATE `scene_tone_probe` A13/E20 and `talk_scene_probe`'s deferral checks: they assert the old
  +5-retry semantics; rewrite them to the queue semantics (they currently force
  `DEFER_BUSY_SCENES = True` — keep that line, the switch now means "queue").
- Builders run only `scene_queue_probe`, `scene_tone_probe`, `talk_scene_probe`, `round_probe`,
  `idle_loops_probe`, `intent_probe` (`run_probes.py --probe ...`) — never `--all`.

---

## ARGON PLAN REVIEW — decisions (2026-10-17, Opus). THESE OVERRIDE THE SECTIONS ABOVE.

Line numbers in the table above are stale; Argon's current ones: talk ~10166/10192, flirt
~10265/10286, `_propose_intimacy` ~5895-5922, `_finish_found` ~6307-6346, act memory ~10912,
cooldown ~11094, goals ~11145, `_DEFERRED_APPLIED` ~12966. Verify each before editing.

1. **Expiry counts pulses too.** Store `first_queued_min` AND `first_queued_tick`
   (`_pulse_tick["n"]`); expired when `_elapsed(rec, now_min, "first_queued_min",
   "first_queued_tick") > 60` (the existing helper ~5519-5548). The clock is player-only.
2. **Drain points.** Call `_drain_scene_queue` right after `_apply_scene_job` in `_pump` AND before
   the `ai_client is None` early return (~13437), each only when `not npc_scene.live()` and
   `not formal_live()`. Add `n.get("pending_scene")` to `_lanes_afoot` (~13080) so the client beat
   does not drop to QUIET_MS while someone waits.
3. **Do NOT fold waiters into `searching`/`skip` or the valet shadow's skip.** In `_castle_pass`
   (~1073) and `_town_pass` (~1839) exempt a waiter ONLY from routine rota drift
   (`castle_room_target`/`town_room_target`), and only when `not night`, not in drama overrides,
   not in `goto_orders`, not in `avoid_orders`, and not moved by `shadow_overrides`. If any of those
   applies, she goes where it says AND her `pending_scene` is popped (log `[queue] ... wait ends`).
4. **Cancel at the doors that move or claim her:** `order_engine.give_order`; valet
   `page_dismiss`/`page_wait`/`page_attend`; `_begin_goto`, `_begin_follow`, `_begin_lead`;
   `npc_scene.open_scene` (for BOTH a and b) and `npc_scene.join`; `idle_engine.on_parley_exit`;
   `_admit_to_parley`. Parley membership has ~14 other direct writers in main.py — do not hook them;
   instead the drain and the league treat a waiter who is in `active_parley_members` as cancelled.
   Also check `pending_scene` beside `search` in `_needs_forced_lane` (~12763), `due_mail` (~13764),
   `date_due` (~13817). In `_league_pick` (~13022-13035) the waiter exclusion goes AFTER
   `if ordered:` so an order turn still reaches her. Avoid circular imports (npc_scene → idle_engine
   via a local import or a tiny `cancel_pending(cid, why)` in idle_engine).
5. **The queued turn's tail.** (a) `*:queued` is NOT added to `_DEFERRED_APPLIED` — no round refund
   (she has had her decision). (b) At queueing time skip the `challenge`, `resolve`, `want_sting`
   blocks (~10828-11086); a `resolve` the decision carried is PARKED with the existing
   `parked_resolve` note and re-armed by `_rearm_parked_word` after the scene opens or the wait is
   dropped — the decision is preserved, not lost. `note_to_self` may run. (c) When the drain OPENS
   the scene, it runs what `_execute`'s tail would have for the success label: act memory,
   needs fill, `record_goal`, the act's cooldown/`next_after`. Factor that tail into a helper used
   by both. (d) In `_finish_found`, `_rearm_parked_word`, `_success` and the "found them" memory
   move AFTER a successful `open_scene` (into the shared success helper); in `_propose_intimacy`,
   `_send_out_for_pair` runs only once `not npc_scene.live()` is confirmed.
6. **Queue only when the slot is truly busy.** At all four sites the `open_scene` False branch
   queues only `if npc_scene.live()`; otherwise it keeps today's non-busy outcome (brood /
   mute / refused) unchanged.
7. **Re-search carries the act.** `_begin_search` gains optional `origin_kind`, `hostile`,
   `flags` (e.g. `{"courting": True}`), `first_queued_min`, `first_queued_tick`, stored on the
   search dict. `_finish_found` checks expiry first (expired → drop + plan note) and, when
   `origin_kind` is set, opens through THAT kind's success helper (meet's `stranger_talk_min`,
   flirt's fill, proposition's send-out), re-queueing with the ORIGINAL timestamps if busy again.
8. **Also out of scope:** `deed_witness._confront` (has its own DEED_WITNESS_TRIES retry),
   `_bite_scene`, `handoff_parley_to_npc_scene` (main.py).
