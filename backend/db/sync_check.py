"""Client/server sync tripwire — no DB, no LLM, runs in under a second.

Asserts the hand-mirrored mood vocabulary stays in sync:
  * game/src/render/mood.ts MOOD_HEX keys == dialogue_actions._MOODS
  * dialogue_actions.CANONICAL_MOODS is a subset of _MOODS
  * every hue in MOOD_HEX is reachable through CANONICAL_MOODS (the LLM is
    only offered the canonical list, so an unreachable hue is dead palette)
  * game/src/core/bindRules.ts BIND DATA == db/bind_rules.mirror_data()

Run standalone:  python db/sync_check.py   (from backend/, or anywhere)
Exit 0 = in sync; exit 1 = drift, with a diff printed.
"""
import os
import re
import sys

_BACKEND = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if _BACKEND not in sys.path:
    sys.path.insert(0, _BACKEND)

import dialogue_actions  # noqa: E402

_MOOD_TS = os.path.join(
    os.path.dirname(_BACKEND), "game", "src", "render", "mood.ts")


def check_moods():
    failures = []
    with open(_MOOD_TS, encoding="utf-8") as f:
        src = f.read()
    block = re.search(r"const MOOD_HEX[^{]*\{(.*?)\};", src, re.DOTALL)
    if not block:
        return [f"could not find MOOD_HEX block in {_MOOD_TS}"]
    pairs = re.findall(r"(\w+):\s*'(#[0-9A-Fa-f]{6})'", block.group(1))
    ts_moods = {k for k, _ in pairs}
    hue_of = dict(pairs)

    server = dialogue_actions._MOODS
    canonical = set(dialogue_actions.CANONICAL_MOODS)

    if ts_moods != server:
        only_ts = sorted(ts_moods - server)
        only_py = sorted(server - ts_moods)
        failures.append(
            "mood.ts MOOD_HEX keys != dialogue_actions._MOODS"
            + (f"; only in mood.ts: {only_ts}" if only_ts else "")
            + (f"; only in _MOODS: {only_py}" if only_py else ""))
    if not canonical <= server:
        failures.append(
            f"CANONICAL_MOODS not subset of _MOODS: {sorted(canonical - server)}")
    all_hues = set(hue_of.values())
    canon_hues = {hue_of[m] for m in canonical if m in hue_of}
    if canon_hues != all_hues:
        failures.append(
            f"hues unreachable via CANONICAL_MOODS: {sorted(all_hues - canon_hues)}")
    return failures


_WISPS_TS = os.path.join(
    os.path.dirname(_BACKEND), "game", "src", "render", "wisps.ts")


def check_contact_emotes():
    """Every CONTACT and staged HANDSHAKE verb must have its own EMOTE_SPECS
    row. An unknown EMOTE falls back to the gentle pulse legitimately; a
    contact verb falling back means a punch and a kiss play as the same
    polite shimmer — a bug, not a default."""
    failures = []
    with open(_WISPS_TS, encoding="utf-8") as f:
        src = f.read()
    block = re.search(
        r"const EMOTE_SPECS: Record<string, EmoteSpec> = \{(.*?)\n\};",
        src, re.DOTALL)
    if not block:
        return [f"could not find EMOTE_SPECS block in {_WISPS_TS}"]
    spec_keys = set(re.findall(r"^\s{2}(\w+):\s*\{", block.group(1),
                               re.MULTILINE))
    staged_handshakes = dialogue_actions._HANDSHAKE_VERBS - {"wrestle"}
    need = dialogue_actions._CONTACT_VERBS | staged_handshakes
    missing = sorted(need - spec_keys)
    if missing:
        failures.append(
            f"contact/handshake verbs with no EMOTE_SPECS row: {missing}")
    return failures


_BIND_TS = os.path.join(
    os.path.dirname(_BACKEND), "game", "src", "core", "bindRules.ts")


def check_bind_rules():
    """The bind table (db/bind_rules.py) and its client mirror
    (game/src/core/bindRules.ts, between BEGIN/END BIND DATA) must carry the
    SAME data: the client greys out what the server refuses, so a drift
    shows the player an option the server will refuse (or hides one it
    would take)."""
    import json
    from db import bind_rules
    try:
        with open(_BIND_TS, encoding="utf-8") as f:
            src = f.read()
    except OSError as exc:
        return [f"could not read {_BIND_TS}: {exc}"]
    m = re.search(r"// BEGIN BIND DATA\s*export const BIND_DATA = (\{.*?\})"
                  r" as const;\s*// END BIND DATA", src, re.DOTALL)
    if not m:
        return [f"could not find the BIND DATA block in {_BIND_TS}"]
    try:
        ts = json.loads(m.group(1))
    except ValueError as exc:
        return [f"bindRules.ts BIND DATA is not plain JSON: {exc}"]
    py = json.loads(json.dumps(bind_rules.mirror_data()))
    if ts == py:
        return []
    diff = sorted(k for k in set(ts) | set(py) if ts.get(k) != py.get(k))
    return [f"bindRules.ts BIND DATA != bind_rules.mirror_data(); "
            f"differing keys: {diff}"]


# The client's rule() / changeFor(), run by node on the TS itself (type
# annotations stripped; bindRules.ts imports nothing), over the cases on stdin.
_BIND_LOGIC_JS = r"""
import { pathToFileURL } from 'node:url';
const m = await import(pathToFileURL(process.argv[1]).href);
let raw = '';
for await (const c of process.stdin) raw += c;
const q = JSON.parse(raw);
const out = {
  rule: q.rule.map(([v, c, n, va, pp]) => m.rule(v, c, { nature: n, variant: va, partnerPosture: pp })),
  change: q.change.map(([a, t, b, v]) => m.changeFor(a, { targetId: t, bedId: b, bindVerb: v })),
};
process.stdout.write(JSON.stringify(out));
"""


def check_bind_logic():
    """The table's LOGIC, not just its data (G#37: the intimate hand-in-hand
    walk and the bed bind's change_for drifted while BIND_DATA stayed equal):
    bind_rules.rule() / change_for() against bindRules.ts rule() / changeFor()
    on every verb x change x nature x shape x partner stance, and every act
    onto / off a shared bed."""
    import json
    import shutil
    import subprocess
    from db import bind_rules as br
    node = shutil.which("node")
    if not node:
        return ["node not found: cannot run bindRules.ts rule()/changeFor()"]
    verbs = list(br.BIND_VERBS) + ["hug"]
    changes = list(br.CHANGES) + ["bogus"]
    shapes = [None] + list(br.ALL_VARIANTS)
    stances = [None, "rest", "seat", "seat_full", "seat_shared", "kneel",
               "stand"]
    rule_q = [[v, c, n, va, pp] for v in verbs for c in changes
              for n in (None, "tender", "intimate", "coupling")
              for va in shapes for pp in stances]
    acts = list(br.ACT_CHANGE) + ["walk", "bogus"]
    change_q = [[a, t, b, v] for a in acts
                for t in (None, "bed1", "chair1") for b in (None, "bed1")
                for v in (None, "lie_beside", "embrace")]
    try:
        res = subprocess.run(
            [node, "--experimental-strip-types", "--no-warnings",
             "--input-type=module", "-e", _BIND_LOGIC_JS, _BIND_TS],
            input=json.dumps({"rule": rule_q, "change": change_q}),
            capture_output=True, text=True, encoding="utf-8", timeout=60)
        ts = json.loads(res.stdout)
    except (OSError, ValueError, subprocess.SubprocessError) as exc:
        return [f"bindRules.ts logic could not be run by node: {exc}"]
    bad = []
    for q, got in zip(rule_q, ts["rule"]):
        v, c, n, va, pp = q
        want = br.rule(v, c, variant=va, partner_posture=pp, nature=n)
        if want != got:
            bad.append(f"rule{tuple(q)}: py {want} ts {got}")
    for q, got in zip(change_q, ts["change"]):
        a, t, b, v = q
        want = br.change_for(a, target_id=t, bed_id=b, bind_verb=v)
        if want != got:
            bad.append(f"change_for{tuple(q)}: py {want!r} ts {got!r}")
    if bad:
        return [f"bindRules.ts logic != bind_rules.py on {len(bad)} cases; "
                f"first: " + "; ".join(bad[:5])]
    return []


def main():
    failures = check_moods()
    failures += check_contact_emotes()
    failures += check_bind_rules()
    failures += check_bind_logic()
    if failures:
        for f in failures:
            print(f"DRIFT: {f}")
        return 1
    print("sync_check: moods in sync "
          f"({len(dialogue_actions._MOODS)} accepted, "
          f"{len(dialogue_actions.CANONICAL_MOODS)} offered to the LLM); "
          "contact/handshake verbs all staged; bind table mirrored")
    return 0


if __name__ == "__main__":
    sys.exit(main())
