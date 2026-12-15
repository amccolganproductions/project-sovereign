# The conductor — the idle engine's loop, rebuilt (2026-10-06, user-approved)

## Why
Measured on the 10-06 session and mapped by two code reads (2026-10-06):
- The model is NOT the bottleneck: prefill ~8k tok/s on the MoE 26B, so a cold 13k-token
  scene prompt costs ~1.7 s to read and the whole call ~3-4 s.
- The SCHEDULE is: the client pulses serially every 6 s (InteriorTier.ts schedulePulse,
  groundsPulse.ts; `PULSE_MS` 6000, `PULSE_LAZY_MS` 20000 after 3 quiet pulses); the server
  throttles at 5 s (`main.PULSE_MIN_GAP_S`); one pulse does ONE thing — a scene line generated
  synchronously inside the request (`npc_scene.advance`), or one idle decision started on a
  background thread and applied on the NEXT pulse (`tick_engine.queue_background`,
  `_pending_decisions`); a live scene locks the whole league out (`idle_engine.pump` ~9829);
  a watched scene runs 4 free lines then freezes on the lord's game minutes
  (`npc_scene.FREE_HEARD_LINES`, `MINUTES_PER_HEARD_LINE`); cooldowns discharge on pulse ticks
  (one pulse = one "minute", `_cooling`), and the league is ranked by urgency, not cycled.
- Result: 6 s at best between actions, ~10 s for decisions, 20 s+ in lazy mode.

## The target (user)
An on-screen action roughly every 10 s at most — whenever anyone is free to act. Big prompts
start early. Game minutes only refresh the league; a truly AFK player (the clock frozen, since a
pulse buys no time) gets at most ONE round, never hours of life in two game minutes.

## Phases
1. **The pipeline.** Exactly one background LLM job in flight whenever work exists. Each pulse:
   (a) apply the finished job (commit the scene line / execute the decision — all DB work on the
   request thread, as today), then (b) immediately build and start the next job (prompt built on
   the request thread; only the model call — and the body referee that follows a scene line — on
   the background thread). Scene lines join the pipeline: `run_dialogue_generation` splits into
   build / call / finish, with the player's own parley path kept byte-identical. The scheduler
   alternates a live scene's lines with league decisions (a scene no longer freezes the keep).
   The server answers each pulse with `next_pulse_ms` (when the in-flight job should be done,
   clamped 1.5-10 s; 20 s only when nothing at all can act) and the client follows it.
2. **The league in rounds, gated by game time.** Everyone eligible gets ONE turn per round, most
   urgent first; nobody gets a second turn in a round. A new round opens only when at least
   `ROUND_MIN` game minutes have passed since the last one opened — never just because the round
   ran out. Souls busy with a long action (asleep, an hour at work, a walk) sit it out. Urgent
   events (mail, a summons, an attack) may jump the queue. Replaces the pulse-tick discharge of
   cooldowns (`_cooling`) for league turns.
3. **Bubbles, not panels.** No dialogue box for an NPC scene the lord can hear, no 4-free-lines
   freeze: scene lines flow at the pipeline's pace and appear as speech bubbles over the
   speakers; the bubble carries the one JOIN button (the existing join door). A whispered line's
   bubble shows the veil ("They lean close, voices too low to catch").
4. **Joining a conversation.** A new idle intent `join_talk`: a soul who has overheard a
   conversation in its room — NPC-to-NPC or the lord's own — may step into it. The idle dossier
   gains TALK IN THE ROOM: who is talking, and WHAT YOU HAVE HEARD SO FAR (the last few lines,
   veiled where whispered). Joining an NPC scene needs scenes where more than two speak (today
   `_two_hander`: only the first two speak); joining the lord's parley goes through
   `_admit_to_parley`, the one door. Prompt text is the orchestrator's.

## Laws for every phase
- The player's parley prompt stays byte-identical unless a phase says otherwise.
- The player's dialogue slot (0) stays the player's alone (user rule, 2026-09-10).
- No new Cypher where an existing reader serves; Kuzu law (AGENTS.md).
- Every string the model reads is the orchestrator's.
