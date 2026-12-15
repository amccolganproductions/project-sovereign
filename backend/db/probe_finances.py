"""
probe_finances.py — headless probe for the finances epic ("The Sovereign's
Purse"), M0: honest money.

Run via run_probe.ps1 probe_finances.py (copies the ACTIVE world to a throwaway dir
and points SOVEREIGN_WORLD_DIR at the copy — the live world is never
touched).

Sections:
  A. formatting golden table (fmt_lsd / compact / bands / calendar) —
     the SAME golden cases are asserted in game/src/core/money.ts's header
     comment, so backend/client drift is visible here
  B. schema idempotency (ensure_schema twice; columns + LedgerNode)
  C. redenomination audit — synthetic fixtures (titled noble / landless
     noble / commoner / title) multiplied by the right factors exactly
     once; second run a no-op; heuristic pence-native stamp; phase-crash
     recovery resumes without double-multiplying stamped phases
  D. new-world seeding bands per tier (generator called directly)
  E. price catalog sanity (anchors ordered; starter kit coherent)
  F. prompt-string audit (stale legacy-gold magnitudes are GONE from
     main.py / travel_events / client; new pence anchors present)
  G. the monthly sweep — determinism (same span twice, byte-identical) and
     catch-up equivalence (N daily passes == one N-day jump)
  H. account arithmetic — wages match the ROLE_CATALOG quota, tribute is
     10% of the coin render, arrears when the coffers run dry (knob-forced)
  I. the larder — renders fill it, the household eats, grain is bought
     against a thin larder (knob-forced)
  J. the valve — draw/deposit conservation, the soft cap's regard price,
     guards (not your title / not affordable)
  K. ten-year sim — 120 monthly sweeps leave the median county treasury
     within sane drift bounds (the anti-inflation check)
  L. market day (M2) — catalog↔OCCUPATIONS integrity, price bounds and
     quarter stability, a synthesized shop's seed/buy/sell conservation,
     till floor, weekly restock, haggle day-factors, hot-goods refusal,
     merchant wealth banding
"""
import datetime
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))
os.environ.setdefault("SOVEREIGN_NO_LLM", "1")

import kuzu  # noqa: E402
from db import world_paths  # noqa: E402
from db import probe_fixtures  # noqa: E402
from db import finance_model as fm  # noqa: E402
from db import finance_engine as fe  # noqa: E402
from db import trade_catalog as tc  # noqa: E402

PASS = 0
FAIL = 0


def check(label, ok, detail=""):
    global PASS, FAIL
    if ok:
        PASS += 1
        print(f"  ok    {label}")
    else:
        FAIL += 1
        print(f"  FAIL  {label}  {detail}")


def _rows(conn, q, p=None):
    res = conn.execute(q, p or {})
    out = []
    while res.has_next():
        out.append(res.get_next())
    return out


def _one(conn, q, p=None):
    r = _rows(conn, q, p)
    return r[0] if r else None


# ---------------------------------------------------------------------------
# A. formatting golden table
# ---------------------------------------------------------------------------

def section_a():
    print("\nA. formatting golden table")
    golden = [
        (0, "0d"), (7, "7d"), (11, "11d"), (12, "1s"), (30, "2s 6d"),
        (240, "£1"), (246, "£1 6d"), (252, "£1 1s"), (530, "£2 4s 2d"),
        (4800, "£20"), (12000, "£50"), (-30, "-2s 6d"), (-530, "-£2 4s 2d"),
    ]
    for pence, want in golden:
        got = fm.fmt_lsd(pence)
        check(f"fmt_lsd({pence}) == '{want}'", got == want, f"got '{got}'")
    compact = [
        (7, "7d"), (54, "4s 6d"), (60, "5s"), (1120, "£4 13s"),
        (240, "£1"), (24000, "£100"), (-54, "-4s 6d"),
    ]
    for pence, want in compact:
        got = fm.fmt_lsd_compact(pence)
        check(f"fmt_lsd_compact({pence}) == '{want}'", got == want, f"got '{got}'")
    check("fmt_lsd tolerates None", fm.fmt_lsd(None) == "0d", fm.fmt_lsd(None))

    bands = [
        (3, "purse", "destitute"), (10, "purse", "lean"),
        (100, "purse", "comfortable"), (500, "purse", "heavy"),
        (2000, "purse", "princely"),
        (1000, "treasury", "poor"), (7000, "treasury", "modest"),
        (13000, "treasury", "prosperous"), (30000, "treasury", "wealthy"),
    ]
    for pence, scale, want in bands:
        got = fm.money_band(pence, scale)
        check(f"money_band({pence},{scale}) == {want}", got == want, got)
    check("describe_money carries both sum and band",
          fm.describe_money(1120) == "£4 13s 4d (a heavy purse)",
          fm.describe_money(1120))

    d = datetime.date
    check("quarter_day_of Michaelmas", fm.quarter_day_of(d(1066, 9, 29)) == "Michaelmas")
    check("quarter_day_of Lady Day", fm.quarter_day_of(d(1066, 3, 25)) == "Lady Day")
    check("quarter_day_of ordinary day", fm.quarter_day_of(d(1066, 5, 4)) is None)
    check("is_account_day on the 1st", fm.is_account_day(d(1066, 7, 1)))
    check("is_account_day mid-month", not fm.is_account_day(d(1066, 7, 15)))
    check("account_title Oct = Michaelmas", fm.account_title(d(1066, 10, 1)) == "the Michaelmas account")
    check("account_title Feb = month name", fm.account_title(d(1066, 2, 1)) == "the February account")


# ---------------------------------------------------------------------------
# B. schema idempotency
# ---------------------------------------------------------------------------

def section_b(conn):
    print("\nB. schema idempotency")
    fe.ensure_schema(conn)
    fe.ensure_schema(conn)

    def cells(table):
        # table_info column ORDER varies by kuzu version (the dossier-epic
        # lesson) — flatten every cell to strings and test membership.
        return {str(c) for r in _rows(conn, f"CALL table_info('{table}') RETURN *")
                for c in r}

    check("Character.stewardship column", "stewardship" in cells("Character"))
    check("LocationNode.larder column", "larder" in cells("LocationNode"))
    check("GameState.finance_state column", "finance_state" in cells("GameState"))
    tables = {str(c) for r in _rows(conn, "CALL show_tables() RETURN *") for c in r}
    check("LedgerNode table exists", "LedgerNode" in tables)
    # roundtrip
    conn.execute("CREATE (l:LedgerNode {id: 'probe_led', title_id: 't', day: 1, "
                 "kind: 'quarter', net: 5, lines: '[]'})")
    got = _one(conn, "MATCH (l:LedgerNode {id: 'probe_led'}) RETURN l.net")
    check("LedgerNode insert roundtrip", got and got[0] == 5)
    conn.execute("MATCH (l:LedgerNode {id: 'probe_led'}) DELETE l")


# ---------------------------------------------------------------------------
# C. redenomination audit
# ---------------------------------------------------------------------------

def _create_full(conn, table, props):
    """CREATE one `table` node with `props`, writing '' / [] into every other STRING /
    STRING[] column the live schema has (read from table_info, so a column added later is
    covered too). Kuzu Law #10 (AGENTS.md): a node CREATE that leaves a STRING column NULL
    on a real world makes the next checkpoint re-encode that column's index without
    re-packing it. 2026-11-10: section C's fixtures set only id/name/gold/is_noble, and
    section G's first save_file (close = checkpoint, reopen) was followed by a native
    0xC0000005 on the next Character string scan (seat_holder's council_of/roles read),
    reproduced in isolation; written in full, the same sequence scans clean."""
    probe_fixtures.create_full(conn, table, props)  # the one shared helper (db/probe_fixtures.py)


def section_c(conn):
    print("\nC. redenomination audit")
    # Synthetic fixtures with known legacy values (every STRING column written: see _create_full).
    _create_full(conn, "TitleNode", {"id": "probe_fin_title", "name": "Probe County",
                                     "tier": "Count", "gold": 100, "military_strength": 1})
    for cid, noble in (("probe_fin_titled", True), ("probe_fin_noble", True),
                       ("probe_fin_commoner", False)):
        _create_full(conn, "Character", {"id": cid, "name": cid, "gold": 10, "is_noble": noble})
    conn.execute("MATCH (c:Character {id: 'probe_fin_titled'}), "
                 "(t:TitleNode {id: 'probe_fin_title'}) "
                 "CREATE (c)-[:HOLDS_TITLE]->(t)")
    # 'probe_fin_titled' holds a title but is ALSO flagged noble; make the
    # title-holding path load-bearing by unflagging is_noble:
    conn.execute("MATCH (c:Character {id: 'probe_fin_titled'}) SET c.is_noble = false")

    prow = _one(conn, "MATCH (p:Character) WHERE 'Player' IN p.roles "
                      "RETURN p.id, coalesce(p.gold, 0) LIMIT 1")
    player_before = int(prow[1]) if prow else None

    # The active world may ALREADY be pence-native (any world saved after
    # the finances epic landed) — then the auditor must REFUSE to double-
    # run, and the ×160 sweep is only observable on a genuinely legacy
    # copy. The scale MATH is still exercised either way by the
    # phase-crash recovery leg below, which forces the phases directly.
    state0 = fe._load_state(conn)
    already = bool((state0.get("redenom") or {}).get("done"))
    ran = fe.ensure_money_scale(conn)

    def gold_of(kind, ident):
        if kind == "t":
            return int(_one(conn, "MATCH (t:TitleNode {id: $i}) RETURN t.gold", {"i": ident})[0])
        return int(_one(conn, "MATCH (c:Character {id: $i}) RETURN c.gold", {"i": ident})[0])

    if already:
        check("a migrated world refuses the double-run", ran is False)
        check("legacy ×160 sweep (self-skips: world already pence-native)",
              gold_of("t", "probe_fin_title") == 100)
    else:
        check("audit ran on a legacy world", ran is True)
        check("title ×160", gold_of("t", "probe_fin_title") == 100 * fm.REDENOM_TITLE_FACTOR,
              str(gold_of("t", "probe_fin_title")))
        check("titled character ×160 (via HOLDS_TITLE, not is_noble)",
              gold_of("c", "probe_fin_titled") == 10 * fm.REDENOM_NOBLE_FACTOR,
              str(gold_of("c", "probe_fin_titled")))
        check("landless noble ×160", gold_of("c", "probe_fin_noble") == 10 * fm.REDENOM_NOBLE_FACTOR)
        check("commoner ×12", gold_of("c", "probe_fin_commoner") == 10 * fm.REDENOM_COMMONER_FACTOR)
        if player_before is not None:
            prow2 = _one(conn, "MATCH (p:Character) WHERE 'Player' IN p.roles "
                               "RETURN coalesce(p.gold, 0) LIMIT 1")
            check("player purse ×160 (a titled noble)",
                  int(prow2[0]) == player_before * fm.REDENOM_NOBLE_FACTOR,
                  f"{player_before} -> {prow2[0]}")

    # Idempotence: second call is a no-op.
    before = gold_of("c", "probe_fin_commoner")
    ran2 = fe.ensure_money_scale(conn)
    check("second run is a no-op", ran2 is False and gold_of("c", "probe_fin_commoner") == before)

    # Heuristic: a stampless world whose titles are already pence-scale is
    # stamped pence-native without touching a value. (Post-migration the
    # AVERAGE title treasury is comfortably above the pence-native floor.)
    conn.execute("MATCH (g:GameState) SET g.finance_state = ''")
    before = gold_of("c", "probe_fin_noble")
    ran3 = fe.ensure_money_scale(conn)
    state = fe._load_state(conn)
    check("stampless pence-scale world stamps pence-native (heuristic)",
          ran3 is False and (state.get("redenom") or {}).get("done") is True
          and "heuristic" in str((state.get("redenom") or {}).get("note", "")),
          str(state.get("redenom")))
    check("heuristic path multiplied nothing", gold_of("c", "probe_fin_noble") == before)

    # Phase-crash recovery: titles stamped done, characters not — the resume
    # must skip titles and run only the character phases. (This re-multiplies
    # every real character on the COPY; fine — the copy is discarded, and no
    # later section reads absolute character gold.)
    conn.execute("MATCH (t:TitleNode {id: 'probe_fin_title'}) SET t.gold = 100")
    for cid in ("probe_fin_titled", "probe_fin_noble", "probe_fin_commoner"):
        conn.execute("MATCH (c:Character {id: $i}) SET c.gold = 10", {"i": cid})
    conn.execute("MATCH (g:GameState) SET g.finance_state = $s",
                 {"s": '{"redenom": {"titles": true}}'})
    fe.ensure_money_scale(conn)
    check("recovery skips the stamped titles phase", gold_of("t", "probe_fin_title") == 100,
          str(gold_of("t", "probe_fin_title")))
    check("recovery runs the unstamped noble phase",
          gold_of("c", "probe_fin_noble") == 10 * fm.REDENOM_NOBLE_FACTOR)
    check("recovery runs the unstamped commoner phase",
          gold_of("c", "probe_fin_commoner") == 10 * fm.REDENOM_COMMONER_FACTOR)
    state = fe._load_state(conn)
    check("recovery ends stamped done", (state.get("redenom") or {}).get("done") is True)


# ---------------------------------------------------------------------------
# D. new-world seeding bands
# ---------------------------------------------------------------------------

def section_d():
    print("\nD. new-world seeding bands")
    from db.generator import generate_character
    today = datetime.date(1066, 1, 1)
    for tier, band in fm.SEED_REALM.items():
        ok_realm = ok_purse = True
        for i in range(12):
            ch = generate_character(f"Probe {tier} {i}", 40, "Male", tier,
                                    is_noble=True, current_date=today)
            if not (band[0] <= ch.realm_gold <= band[1]):
                ok_realm = False
            if ch.gold != int(ch.realm_gold * fm.PURSE_FRAC):
                ok_purse = False
        check(f"{tier} realm seeds within {band}", ok_realm)
        check(f"{tier} purse = {fm.PURSE_FRAC:.0%} of realm", ok_purse)
    lo, hi = fm.SEED_LANDLESS_NOBLE
    ok = all(lo <= generate_character(f"Probe LN {i}", 30, "Male", None, is_noble=True,
                                      current_date=today).gold <= hi for i in range(12))
    check(f"landless noble purse within {fm.SEED_LANDLESS_NOBLE}", ok)
    lo, hi = fm.SEED_PEASANT
    ok = all(lo <= generate_character(f"Probe P {i}", 30, "Female", None, is_noble=False,
                                      current_date=today).gold <= hi for i in range(12))
    check(f"peasant purse within {fm.SEED_PEASANT}", ok)


# ---------------------------------------------------------------------------
# E. price catalog sanity
# ---------------------------------------------------------------------------

def section_e():
    print("\nE. price catalog sanity")
    p = tc.good_price
    check("livestock ladder: hen <= sheep < pig < cow < ox < horse",
          p("hen") <= p("sheep") < p("pig") < p("cow") < p("ox") < p("riding_horse"))
    check("arms ladder: knife < spear < sword < mail < helm",
          p("knife") < p("spear") < p("sword") < p("mail_shirt") < p("helm"))
    check("bread cheaper than a day of provisions", p("loaf") <= p("provisions_day"))
    check("every good priced >= 1d and classed",
          all(v[1] >= 1 and v[2] for v in tc.GOODS.values()))
    # Anchor cross-check: the starter kit's Hunting Knife shares the
    # catalog's knife price, so old items and new prices agree.
    import inventory_api
    kit = {name: value for name, value, _bonus in inventory_api._starter_kit("Probe")}
    check("starter Hunting Knife == catalog knife price",
          kit.get("Hunting Knife") == p("knife"), str(kit))
    check("starter kit values stay pence-plausible (max 120d signet)",
          max(kit.values()) == 120)


# ---------------------------------------------------------------------------
# F. prompt-string audit
# ---------------------------------------------------------------------------

def _read(relpath):
    root = os.path.dirname(os.path.dirname(HERE))  # project root
    with open(os.path.join(root, relpath), "r", encoding="utf-8") as f:
        return f.read()


def section_f():
    print("\nF. prompt-string audit")
    main_src = _read(os.path.join("backend", "main.py"))
    check("narrator no longer speaks of 'sovereign coins'",
          "sovereign coins" not in main_src)
    check("narrator delta bounds re-anchored (no '(-1 to -100)')",
          "(-1 to -100)" not in main_src)
    check("stated_facts example no longer '50 sovereigns'",
          "50 sovereigns" not in main_src)
    check("no numeric wealth blur ('Estimated around') left in prompts",
          "Estimated around" not in main_src)
    # The dialogue prompt moved out of main.py into dialogue_prompts.py
    # (10-02); the grammar lives wherever the prompt does.
    prompts_src = _read(os.path.join("backend", "dialogue_prompts.py"))
    check("give-coin grammar teaches pence",
          "SILVER PENNIES" in main_src + prompts_src)
    # RETIRED 2026-10-06 (user decision): the "narrator gold clamp (3 pounds a
    # scene)" lived in deed_engine._apply_stat_effects and bounded the coin a
    # resolver MODEL proposed for a typed solo deed. That lane - the lord's
    # free-text deed box - is gone, so no model proposes a coin delta any more
    # and there is nothing to clamp; every coin that moves now moves through a
    # real flow (purchase, board, dice, give). This pins the removal so a model
    # cannot quietly be handed the purse again.
    deed_src = _read(os.path.join("backend", "deed_engine.py"))
    check("no model-proposed coin lane remains in deed_engine",
          "_apply_stat_effects" not in deed_src
          and "min(720, int(delta))" not in deed_src)

    te_src = _read(os.path.join("backend", "db", "travel_events.py"))
    for stale in (" gold poorer", "} gold at the pass", "} gold, quietly",
                  "gold gone for nothing", "10 + 5 *"):
        check(f"travel_events stale literal gone: '{stale.strip()}'",
              stale not in te_src)

    ui_src = _read(os.path.join("game", "src", "ui", "UIOverlay.ts"))
    check("satchel no longer says 'deniers'", "deniers" not in ui_src)
    ts_money = _read(os.path.join("game", "src", "core", "money.ts"))
    check("client money mirror exists", "fmtLSD" in ts_money and "240" in ts_money)


# ---------------------------------------------------------------------------
# M1 harness — snapshot/restore of the whole finance-touchable surface
# (the drama-probe lesson: reset less than everything and you compare
# pollution, not behavior)
# ---------------------------------------------------------------------------

# The wave-2 stores (Realm Statecraft): the dungeon's prisoners and escapes, the
# envoys and instruments, the spies' dated knowledge. And the souls' columns
# the officers' steps write: skills.learn_skill's three, piety.
# 2026-10-25 (scarcity P4): religion_state joins them - an NPC ruler's endowment writes
# the once-a-year ledger (religion_state["endow"][house] = year) that rm.endow reads, so a
# restore that left branch A's entry behind made branch B answer "given_this_year" and skip
# the glebe the daily run gave: a restore gap, not a catch-up difference (the engine is
# keyed to the simulated day in both runs).
_WAVE2_STATE_COLS = ("dungeon_state", "diplomacy_state", "knowledge_state", "religion_state")
_SOUL_COLS = ("piety", "martial", "stewardship", "diplomacy", "intrigue", "learning", "lance_men")


def _fin_snapshot(conn):
    snap = {}
    snap["titles"] = [(r[0], int(r[1])) for r in _rows(
        conn, "MATCH (t:TitleNode) RETURN t.id, coalesce(t.gold, 0) "
              "ORDER BY t.id")]
    snap["ledger"] = [(r[0], r[1], int(r[2]), r[3], int(r[4]), r[5])
                      for r in _rows(conn, "MATCH (l:LedgerNode) RETURN l.id, "
                                           "l.title_id, l.day, l.kind, l.net, "
                                           "l.lines ORDER BY l.id")]
    snap["larder"] = [(r[0], int(r[1])) for r in _rows(
        conn, "MATCH (l:LocationNode) WHERE coalesce(l.larder, -1) >= 0 "
              "RETURN l.id, l.larder ORDER BY l.id")]
    fs = _one(conn, "MATCH (g:GameState) RETURN coalesce(g.finance_state, '')")
    snap["fs"] = fs[0] if fs else ""
    # Finances II widened the sweep's surface: county blobs (banditry drift,
    # works), purses (the skim, a creditor's render), the journeys (trains).
    snap["county_blobs"] = [(r[0], r[1] or "") for r in _rows(
        conn, "MATCH (l:LocationNode {type: 'County'}) RETURN l.id, l.blob "
              "ORDER BY l.id")]
    snap["purses"] = {r[0]: int(r[1]) for r in _rows(
        conn, "MATCH (c:Character) RETURN c.id, coalesce(c.gold, 0)")}
    jr = _one(conn, "MATCH (g:GameState) RETURN coalesce(g.journeys, '')")
    snap["journeys"] = jr[0] if jr else ""
    # Military options widened it again: the people of every county (drift,
    # growth, the larder's unrest) ride GameState.manpower_state.
    mp = _one(conn, "MATCH (g:GameState) RETURN coalesce(g.manpower_state, '')")
    snap["manpower"] = mp[0] if mp else ""
    try:
        from db import econ as _econ
        _econ.ensure_schema(conn)
        ec_row = _one(conn, "MATCH (g:GameState) RETURN coalesce(g.econ_state, '')")
        snap["econ"] = ec_row[0] if ec_row else ""
    except Exception:
        snap["econ"] = ""
    snap["~merch_loc"] = {
        r[0]: r[1] for r in _rows(
            conn,
            "MATCH (c:Character)-[:LOCATED_IN]->(l:LocationNode) "
            "WHERE 'Merchant' IN c.roles RETURN c.id, l.id ORDER BY c.id, l.id",
        )
    }
    # Realm Statecraft wave 2 widened it a third time (the 10-14 gate: the
    # missions' contest reads OPINION_OF and the learned skills, so a restore
    # that left either behind made run 2 start from run 1's world, and the
    # equivalence checks compared pollution, not behaviour).
    # The dungeon's, the envoys' and the spies' stores ride GameState.
    snap["gs"] = {col: (_one(conn, f"MATCH (g:GameState) RETURN coalesce(g.{col}, '')")
                        or [""])[0] for col in _WAVE2_STATE_COLS}
    # What the officers' steps write onto the souls: the learned skills (-1 =
    # not yet learned) and the piety the daily prayer moves.
    snap["souls"] = {r[0]: tuple(r[1:]) for r in _rows(
        conn, "MATCH (c:Character) RETURN c.id, " + ", ".join(
            f"coalesce(c.{col}, -1)" for col in _SOUL_COLS))}
    # The graph edges the wave-2 steps mint and bend: opinion (bumps), who has
    # met whom (envoys, spies), the facts known, the held, the claims.
    snap["opinion"] = {f"{r[0]}>{r[1]}": int(r[2] or 0) for r in _rows(
        conn, "MATCH (a:Character)-[r:OPINION_OF]->(b:Character) "
              "RETURN a.id, b.id, r.score")}
    # 2026-10-25 (scarcity P4): the esteem flags too. A feast's guests judge the host by their
    # values (virtues.judge): the ESTEEM_OF edge carries the once-per-pole grace-or-gall roll
    # ("rolled"), so a restore that left branch A's edges behind made branch B skip the envy
    # and its opinion/stress the daily run had paid - a restore gap, compared and put back.
    snap["esteem"] = {f"{r[0]}>{r[1]}": (int(r[2] or 0), bool(r[3]), bool(r[4]), r[5] or "")
                      for r in _rows(
        conn, "MATCH (a:Character)-[r:ESTEEM_OF]->(b:Character) "
              "RETURN a.id, b.id, r.score, r.reproach, r.admires, r.rolled")}
    snap["met"] = sorted((r[0], r[1]) for r in _rows(
        conn, "MATCH (a:Character)-[:HAS_MET]->(b:Character) RETURN a.id, b.id"))
    snap["facts"] = sorted(tuple(r) for r in _rows(
        conn, "MATCH (a:Character)-[r:KNOWS_FACT]->(b:Character) "
              "RETURN a.id, b.id, r.key, r.via, r.source_id, r.claim, "
              "r.learned_minute"))
    snap["prisoners"] = sorted(tuple(r) for r in _rows(
        conn, "MATCH (c:Character)-[r:PRISONER_OF]->(t:TitleNode) "
              "RETURN c.id, t.id, r.war_id, r.since_day, r.ransom"))
    snap["claims"] = sorted(tuple(r) for r in _rows(
        conn, "MATCH (c:Character)-[r:CLAIM_ON]->(t:TitleNode) "
              "RETURN c.id, t.id, r.kind, r.since_day, r.expires_day"))
    # Restore-only (the "~" keys are not compared): the towns' market stock
    # the weekly trains seed.
    snap["~settlements"] = {r[0]: r[1] or "" for r in _rows(
        conn, "MATCH (l:LocationNode {type: 'Settlement'}) RETURN l.id, l.blob")}
    # Realm Statecraft wave 3 widened it a fourth time: the ruler AI's council
    # swaps (after the month's commit) move roles and council_of, record the
    # dismissal deed (with its knowers) and may mint a rival - so a restore
    # that left them behind made run 2 review a council run 1 had already
    # changed. Roles and rivals are compared; the deeds are restore-only.
    snap["roles"] = {r[0]: (json.dumps([str(x) for x in (r[1] or [])]),
                            r[2] or "")
                     for r in _rows(conn, "MATCH (c:Character) RETURN c.id, c.roles, "
                                          "coalesce(c.council_of, '')")}
    snap["rivals"] = sorted((r[0], r[1]) for r in _rows(
        conn, "MATCH (a:Character)-[:IS_RIVAL]->(b:Character) RETURN a.id, b.id"))
    # Macro-economy M6 (db/risings.py): a rising moves HOLDS_TITLE, rewrites
    # HEIR_TO, strikes GOVERNS and CLAIM_ON, restyles the winner's name and a
    # crushed one bumps FEAR_OF. All compared, all put back.
    snap["holds"] = sorted((r[0], r[1]) for r in _rows(
        conn, "MATCH (c:Character)-[:HOLDS_TITLE]->(t:TitleNode) RETURN c.id, t.id"))
    snap["heirs"] = sorted((r[0], r[1], int(r[2] or 0)) for r in _rows(
        conn, "MATCH (c:Character)-[h:HEIR_TO]->(t:TitleNode) "
              "RETURN c.id, t.id, h.line_of_succession"))
    snap["governs"] = sorted((r[0], r[1], int(r[2] or 0)) for r in _rows(
        conn, "MATCH (c:Character)-[g:GOVERNS]->(t:TitleNode) "
              "RETURN c.id, t.id, g.since_day"))
    snap["fear"] = {f"{r[0]}>{r[1]}": int(r[2] or 0) for r in _rows(
        conn, "MATCH (a:Character)-[r:FEAR_OF]->(b:Character) "
              "RETURN a.id, b.id, r.score")}
    snap["names"] = {r[0]: r[1] or "" for r in _rows(
        conn, "MATCH (c:Character) RETURN c.id, c.name")}
    snap["~deeds"] = sorted(r[0] for r in _rows(conn, "MATCH (d:Deed) RETURN d.id"))
    return snap


def _fin_restore(conn, snap):
    for tid, g in snap["titles"]:
        conn.execute("MATCH (t:TitleNode {id: $t}) SET t.gold = $g",
                     {"t": tid, "g": g})
    conn.execute("MATCH (l:LedgerNode) DELETE l")
    for lid, tid, day, kind, net, lines in snap["ledger"]:
        conn.execute("CREATE (l:LedgerNode {id: $id, title_id: $t, day: $d, "
                     "kind: $k, net: $n, lines: $ls})",
                     {"id": lid, "t": tid, "d": day, "k": kind, "n": net,
                      "ls": lines})
    conn.execute("MATCH (l:LocationNode) WHERE coalesce(l.larder, -1) >= 0 "
                 "SET l.larder = -1")
    for lid, v in snap["larder"]:
        conn.execute("MATCH (l:LocationNode {id: $id}) SET l.larder = $v",
                     {"id": lid, "v": v})
    conn.execute("MATCH (g:GameState) SET g.finance_state = $s",
                 {"s": snap["fs"]})
    for lid, blob in snap.get("county_blobs") or []:
        conn.execute("MATCH (l:LocationNode {id: $id}) SET l.blob = $b",
                     {"id": lid, "b": blob})
    # A restore is a new world on the same connection: econ's once-a-connection legacy-harbour
    # guard (econ.ensure_seeded) belongs to the world that was just replaced. Left set, the
    # branch after a restore skipped the seed the first branch ran, and daily != jump.
    # (econ_seed_probe pops it the same way.)
    getattr(conn, "__dict__", {}).pop("_sov_harbours_legacy", None)
    want = snap.get("purses") or {}
    if want:
        # Only the purses that moved — a world holds thousands of souls.
        # A soul minted AFTER the snapshot (a shipmaster, a carter - they mint
        # with an empty purse, deterministically by id) did not exist at base:
        # its purse goes back to 0, or the next branch would start with the
        # last branch's earnings.
        for r in _rows(conn, "MATCH (c:Character) RETURN c.id, coalesce(c.gold, 0)"):
            target = want.get(r[0], 0)
            if int(r[1]) != target:
                conn.execute("MATCH (c:Character {id: $id}) SET c.gold = $g",
                             {"id": r[0], "g": target})
    if "journeys" in snap:
        conn.execute("MATCH (g:GameState) SET g.journeys = $j",
                     {"j": snap["journeys"]})
    if "manpower" in snap:
        conn.execute("MATCH (g:GameState) SET g.manpower_state = $m",
                     {"m": snap["manpower"]})
    if "econ" in snap:
        try:
            cur_ec_raw = (_one(conn, "MATCH (g:GameState) RETURN coalesce(g.econ_state, '')") or [""])[0]
            cur_ec = json.loads(cur_ec_raw) if cur_ec_raw else {}
        except Exception:
            cur_ec = {}
        try:
            snap_ec = json.loads(snap["econ"]) if snap["econ"] else {}
        except Exception:
            snap_ec = {}
        cur_merch = {
            cid
            for ids in ((cur_ec.get("merchants") if isinstance(cur_ec, dict) else None) or {}).values()
            for cid in (ids or [])
            if cid
        }
        snap_merch = {
            cid
            for ids in ((snap_ec.get("merchants") if isinstance(snap_ec, dict) else None) or {}).values()
            for cid in (ids or [])
            if cid
        }
        keep_chars = set((snap.get("purses") or {}).keys()) | snap_merch
        extra_merch = sorted(
            (cur_merch - snap_merch)
            | {
                r[0]
                for r in _rows(
                    conn,
                    "MATCH (c:Character) WHERE 'Merchant' IN c.roles RETURN c.id",
                )
                if r[0] not in keep_chars
            }
        )
        if extra_merch:
            conn.execute(
                "MATCH (c:Character) WHERE c.id IN $ids DETACH DELETE c",
                {"ids": extra_merch},
            )
        conn.execute("MATCH (g:GameState) SET g.econ_state = $e",
                     {"e": snap["econ"]})
        conn.__dict__.pop("_sov_econ_raw", None)
    conn.__dict__.pop("_sov_paymaster_clean_months", None)
    if hasattr(conn, "real"):
        conn.real.__dict__.pop("_sov_paymaster_clean_months", None)
    want_mloc = snap.get("~merch_loc") or {}
    if want_mloc:
        for cid, lid in sorted(want_mloc.items()):
            cur_l = _one(
                conn,
                "MATCH (c:Character {id: $id})-[:LOCATED_IN]->(l:LocationNode) "
                "RETURN l.id ORDER BY l.id LIMIT 1",
                {"id": cid},
            )
            if not cur_l or cur_l[0] != lid:
                conn.execute(
                    "MATCH (c:Character {id: $id})-[r:LOCATED_IN]->(:LocationNode) DELETE r",
                    {"id": cid},
                )
                conn.execute(
                    "MATCH (c:Character {id: $id}), (l:LocationNode {id: $lid}) "
                    "CREATE (c)-[:LOCATED_IN]->(l)",
                    {"id": cid, "lid": lid},
                )
    for col, v in (snap.get("gs") or {}).items():
        conn.execute(f"MATCH (g:GameState) SET g.{col} = $v", {"v": v})
    souls = snap.get("souls") or {}
    if souls:
        # Only the souls that moved.
        for r in _rows(conn, "MATCH (c:Character) RETURN c.id, " + ", ".join(
                f"coalesce(c.{col}, -1)" for col in _SOUL_COLS)):
            want_row = souls.get(r[0])
            if want_row is not None and tuple(r[1:]) != tuple(want_row):
                conn.execute("MATCH (c:Character {id: $id}) SET " + ", ".join(
                    f"c.{col} = ${col}" for col in _SOUL_COLS),
                    dict({"id": r[0]}, **dict(zip(_SOUL_COLS, want_row))))
    if "opinion" in snap:
        cur = {f"{r[0]}>{r[1]}": int(r[2] or 0) for r in _rows(
            conn, "MATCH (a:Character)-[r:OPINION_OF]->(b:Character) "
                  "RETURN a.id, b.id, r.score")}
        want = snap["opinion"]
        for key in sorted(set(cur) - set(want)):
            a, b = key.split(">", 1)
            conn.execute("MATCH (a:Character {id: $a})-[r:OPINION_OF]->"
                         "(b:Character {id: $b}) DELETE r", {"a": a, "b": b})
        for key, sc in sorted(want.items()):
            a, b = key.split(">", 1)
            if key not in cur:
                conn.execute("MATCH (a:Character {id: $a}), (b:Character {id: $b}) "
                             "CREATE (a)-[:OPINION_OF {score: $s}]->(b)",
                             {"a": a, "b": b, "s": sc})
            elif cur[key] != sc:
                conn.execute("MATCH (a:Character {id: $a})-[r:OPINION_OF]->"
                             "(b:Character {id: $b}) SET r.score = $s",
                             {"a": a, "b": b, "s": sc})
    if "esteem" in snap:
        cur = {f"{r[0]}>{r[1]}": (int(r[2] or 0), bool(r[3]), bool(r[4]), r[5] or "")
               for r in _rows(
            conn, "MATCH (a:Character)-[r:ESTEEM_OF]->(b:Character) "
                  "RETURN a.id, b.id, r.score, r.reproach, r.admires, r.rolled")}
        want = snap["esteem"]
        for key in sorted(set(cur) - set(want)):
            a, b = key.split(">", 1)
            conn.execute("MATCH (a:Character {id: $a})-[r:ESTEEM_OF]->"
                         "(b:Character {id: $b}) DELETE r", {"a": a, "b": b})
        for key, (sc, rp, ad, ro) in sorted(want.items()):
            a, b = key.split(">", 1)
            if key not in cur:
                conn.execute("MATCH (a:Character {id: $a}), (b:Character {id: $b}) "
                             "CREATE (a)-[:ESTEEM_OF {score: $s, reproach: $r, admires: $m, "
                             "rolled: $o}]->(b)",
                             {"a": a, "b": b, "s": sc, "r": rp, "m": ad, "o": ro})
            elif cur[key] != (sc, rp, ad, ro):
                conn.execute("MATCH (a:Character {id: $a})-[e:ESTEEM_OF]->"
                             "(b:Character {id: $b}) SET e.score = $s, e.reproach = $r, "
                             "e.admires = $m, e.rolled = $o",
                             {"a": a, "b": b, "s": sc, "r": rp, "m": ad, "o": ro})
        # the esteem day tally and flag-transition set are process-local (virtues.py): a branch
        # that spent a day's allowance must not leave the next branch's same day short
        from db import virtues as _virtues
        _virtues.reset_tallies()
    if "met" in snap:
        cur = {tuple(r) for r in _rows(
            conn, "MATCH (a:Character)-[:HAS_MET]->(b:Character) RETURN a.id, b.id")}
        want = {tuple(r) for r in snap["met"]}
        for (a, b) in sorted(cur - want):
            conn.execute("MATCH (a:Character {id: $a})-[r:HAS_MET]->"
                         "(b:Character {id: $b}) DELETE r", {"a": a, "b": b})
        for (a, b) in sorted(want - cur):
            conn.execute("MATCH (a:Character {id: $a}), (b:Character {id: $b}) "
                         "CREATE (a)-[:HAS_MET]->(b)", {"a": a, "b": b})
    # The small edge tables are re-laid whole (a multigraph: no key to diff on).
    if "facts" in snap:
        # KNOWS_FACT is NOT small any more (11-11: 69,537 edges on the testbed
        # once the towns were peopled): re-laid whole it cost ~70k executes,
        # ~100 s a restore, ten restores a run, and the probe overran its
        # 5400 s timeout. Diffed instead, like HAS_MET above. A multigraph has
        # no key, so the whole row is the key and the COUNT is diffed: a row
        # whose count differs has every copy deleted and the wanted number
        # re-laid. NULL reads as ''/0 on both sides - what the re-lay wrote.
        from collections import Counter

        def _fact_key(r):
            a, b, key, via, src, claim, minute = r
            return (a, b, key or "", via or "", src or "", claim or "",
                    int(minute or 0))
        cur = Counter(_fact_key(r) for r in _rows(
            conn, "MATCH (a:Character)-[r:KNOWS_FACT]->(b:Character) "
                  "RETURN a.id, b.id, r.key, r.via, r.source_id, r.claim, "
                  "r.learned_minute"))
        want = Counter(_fact_key(r) for r in snap["facts"])
        for fk in sorted(set(cur) | set(want)):
            if cur[fk] == want[fk]:
                continue
            a, b, key, via, src, claim, minute = fk
            p = {"a": a, "b": b, "k": key, "v": via, "s": src, "c": claim,
                 "m": minute}
            if cur[fk]:
                conn.execute(
                    "MATCH (a:Character {id: $a})-[r:KNOWS_FACT]->"
                    "(b:Character {id: $b}) "
                    "WHERE coalesce(r.key, '') = $k AND coalesce(r.via, '') = $v "
                    "AND coalesce(r.source_id, '') = $s "
                    "AND coalesce(r.claim, '') = $c "
                    "AND coalesce(r.learned_minute, 0) = $m DELETE r", p)
            for _ in range(want[fk]):
                conn.execute(
                    "MATCH (a:Character {id: $a}), (b:Character {id: $b}) "
                    "CREATE (a)-[:KNOWS_FACT {key: $k, via: $v, source_id: $s, "
                    "claim: $c, learned_minute: $m}]->(b)", p)
    if "prisoners" in snap:
        conn.execute("MATCH (:Character)-[r:PRISONER_OF]->(:TitleNode) DELETE r")
        for cid, tid, war, since, ransom in snap["prisoners"]:
            conn.execute(
                "MATCH (c:Character {id: $c}), (t:TitleNode {id: $t}) "
                "CREATE (c)-[:PRISONER_OF {war_id: $w, since_day: $d, "
                "ransom: $r}]->(t)",
                {"c": cid, "t": tid, "w": war or "", "d": int(since or 0),
                 "r": int(ransom or 0)})
    if "claims" in snap:
        conn.execute("MATCH (:Character)-[r:CLAIM_ON]->(:TitleNode) DELETE r")
        for cid, tid, kind, since, exp in snap["claims"]:
            conn.execute(
                "MATCH (c:Character {id: $c}), (t:TitleNode {id: $t}) "
                "CREATE (c)-[:CLAIM_ON {kind: $k, since_day: $d, "
                "expires_day: $e}]->(t)",
                {"c": cid, "t": tid, "k": kind or "", "d": int(since or 0),
                 "e": int(exp or 0)})
    if "roles" in snap:
        want = snap["roles"]
        for r in _rows(conn, "MATCH (c:Character) RETURN c.id, c.roles, "
                             "coalesce(c.council_of, '')"):
            w = want.get(r[0])
            cur = (json.dumps([str(x) for x in (r[1] or [])]), r[2] or "")
            if w is not None and tuple(w) != cur:
                conn.execute("MATCH (c:Character {id: $id}) SET c.roles = $r, "
                             "c.council_of = $o",
                             {"id": r[0], "r": json.loads(w[0]), "o": w[1]})
    if "rivals" in snap:
        cur = {tuple(r) for r in _rows(
            conn, "MATCH (a:Character)-[:IS_RIVAL]->(b:Character) RETURN a.id, b.id")}
        want = {tuple(r) for r in snap["rivals"]}
        for (a, b) in sorted(cur - want):
            conn.execute("MATCH (a:Character {id: $a})-[r:IS_RIVAL]->"
                         "(b:Character {id: $b}) DELETE r", {"a": a, "b": b})
        for (a, b) in sorted(want - cur):
            conn.execute("MATCH (a:Character {id: $a}), (b:Character {id: $b}) "
                         "CREATE (a)-[:IS_RIVAL]->(b)", {"a": a, "b": b})
    if "holds" in snap:
        cur = {tuple(r) for r in _rows(
            conn, "MATCH (c:Character)-[:HOLDS_TITLE]->(t:TitleNode) RETURN c.id, t.id")}
        want = {tuple(r) for r in snap["holds"]}
        for (c, t) in sorted(cur - want):
            conn.execute("MATCH (c:Character {id: $c})-[h:HOLDS_TITLE]->"
                         "(t:TitleNode {id: $t}) DELETE h", {"c": c, "t": t})
        for (c, t) in sorted(want - cur):
            conn.execute("MATCH (c:Character {id: $c}), (t:TitleNode {id: $t}) "
                         "CREATE (c)-[:HOLDS_TITLE]->(t)", {"c": c, "t": t})
    if "heirs" in snap:
        cur = {tuple(r) for r in _rows(
            conn, "MATCH (c:Character)-[h:HEIR_TO]->(t:TitleNode) "
                  "RETURN c.id, t.id, h.line_of_succession")}
        want = {tuple(r) for r in snap["heirs"]}
        for (c, t, rk) in sorted(cur - want):
            conn.execute("MATCH (c:Character {id: $c})-[h:HEIR_TO]->"
                         "(t:TitleNode {id: $t}) DELETE h", {"c": c, "t": t})
        for (c, t, rk) in sorted(want - cur):
            conn.execute("MATCH (c:Character {id: $c}), (t:TitleNode {id: $t}) "
                         "CREATE (c)-[:HEIR_TO {line_of_succession: $r}]->(t)",
                         {"c": c, "t": t, "r": int(rk)})
    if "governs" in snap:
        cur = {tuple(r) for r in _rows(
            conn, "MATCH (c:Character)-[g:GOVERNS]->(t:TitleNode) "
                  "RETURN c.id, t.id, g.since_day")}
        want = {tuple(r) for r in snap["governs"]}
        for (c, t, sd) in sorted(cur - want):
            conn.execute("MATCH (c:Character {id: $c})-[g:GOVERNS]->"
                         "(t:TitleNode {id: $t}) DELETE g", {"c": c, "t": t})
        for (c, t, sd) in sorted(want - cur):
            conn.execute("MATCH (c:Character {id: $c}), (t:TitleNode {id: $t}) "
                         "CREATE (c)-[:GOVERNS {since_day: $s}]->(t)",
                         {"c": c, "t": t, "s": int(sd)})
    if "fear" in snap:
        cur = {f"{r[0]}>{r[1]}": int(r[2] or 0) for r in _rows(
            conn, "MATCH (a:Character)-[r:FEAR_OF]->(b:Character) "
                  "RETURN a.id, b.id, r.score")}
        want = snap["fear"]
        for key in sorted(set(cur) - set(want)):
            a, b = key.split(">", 1)
            conn.execute("MATCH (a:Character {id: $a})-[r:FEAR_OF]->"
                         "(b:Character {id: $b}) DELETE r", {"a": a, "b": b})
        for key, sc in sorted(want.items()):
            a, b = key.split(">", 1)
            if key not in cur:
                conn.execute("MATCH (a:Character {id: $a}), (b:Character {id: $b}) "
                             "CREATE (a)-[:FEAR_OF {score: $s}]->(b)",
                             {"a": a, "b": b, "s": sc})
            elif cur[key] != sc:
                conn.execute("MATCH (a:Character {id: $a})-[r:FEAR_OF]->"
                             "(b:Character {id: $b}) SET r.score = $s",
                             {"a": a, "b": b, "s": sc})
    if "names" in snap:
        for r in _rows(conn, "MATCH (c:Character) RETURN c.id, c.name"):
            nm = snap["names"].get(r[0])
            if nm is not None and (r[1] or "") != nm:
                conn.execute("MATCH (c:Character {id: $id}) SET c.name = $n",
                             {"id": r[0], "n": nm})
    if "~deeds" in snap:
        keep = set(snap["~deeds"])
        extra = sorted(r[0] for r in _rows(conn, "MATCH (d:Deed) RETURN d.id")
                       if r[0] not in keep)
        if extra:
            conn.execute("MATCH (d:Deed) WHERE d.id IN $ids DETACH DELETE d",
                         {"ids": extra})
    want_blobs = snap.get("~settlements") or {}
    if want_blobs:
        for r in _rows(conn, "MATCH (l:LocationNode {type: 'Settlement'}) "
                             "RETURN l.id, l.blob"):
            if r[0] in want_blobs and (r[1] or "") != want_blobs[r[0]]:
                conn.execute("MATCH (l:LocationNode {id: $id}) SET l.blob = $b",
                             {"id": r[0], "b": want_blobs[r[0]]})


def _snap_bytes(snap):
    import json as _json
    return _json.dumps({k: v for k, v in snap.items() if not k.startswith("~")},
                       sort_keys=True, default=str)


def _snap_diff(a, b, limit=3):
    """The first differing keys/rows between two snapshots, as short lines
    (a failing equivalence check names WHAT differs, not just that it does)."""
    out = []
    for k in sorted(set(a) | set(b)):
        va, vb = a.get(k), b.get(k)
        if va == vb:
            continue
        if isinstance(va, list) and isinstance(vb, list):
            sa, sb = set(map(repr, va)), set(map(repr, vb))
            only_a = [r for r in va if repr(r) not in sb][:limit]
            only_b = [r for r in vb if repr(r) not in sa][:limit]
            out.append(f"{k}: {len(va)} vs {len(vb)} rows; "
                       f"only-daily {only_a!r:.300}; only-other {only_b!r:.300}")
        elif isinstance(va, dict) and isinstance(vb, dict):
            ks = [x for x in sorted(set(va) | set(vb), key=str)
                  if va.get(x) != vb.get(x)][:limit]
            out.append(f"{k}: differing keys {[(x, va.get(x), vb.get(x)) for x in ks]!r:.400}")
        elif isinstance(va, str) and isinstance(vb, str):
            i = next((n for n, (x, y) in enumerate(zip(va, vb)) if x != y),
                     min(len(va), len(vb)))
            out.append(f"{k}: strings differ at char {i}: "
                       f"daily ...{va[max(0, i - 80):i + 120]!r} | "
                       f"other ...{vb[max(0, i - 80):i + 120]!r}")
        else:
            out.append(f"{k}: {va!r:.200} vs {vb!r:.200}")
    return "; ".join(out) if out else "no differing key"


def _set_knob(attr, value):
    """Crank a finance_model knob on EVERY loaded module instance (the
    war-probe duality lesson: bare vs db.-prefixed imports are two module
    objects). Returns [(module, old)] for restore."""
    out = []
    for name, m in list(sys.modules.items()):
        if m is None or not name.split(".")[-1] == "finance_model":
            continue
        if hasattr(m, attr):
            out.append((m, getattr(m, attr)))
            setattr(m, attr, value)
    return out


def _unset_knob(attr, saved):
    for m, old in saved:
        setattr(m, attr, old)


def _today_ord(conn):
    row = _one(conn, "MATCH (g:GameState) RETURN g.current_date")
    d = row[0]
    if hasattr(d, "date"):
        d = d.date()
    return d.toordinal()


def _player_title(conn):
    """(pid, title_id, tier, name) of the title his household is billed on: his TOP title
    (lieges.top_title), not the first by id - a lord holding his county AND a realm title sorts
    the county first, and the wages / retinue / grain lines live on the realm's account
    (11-04: 'wages line [] vs 495', arrears on title_player_realm)."""
    row = _one(conn, "MATCH (p:Character)-[:HOLDS_TITLE]->(t:TitleNode) "
                     "WHERE 'Player' IN p.roles RETURN p.id, t.id, t.tier, "
                     "t.name ORDER BY t.id LIMIT 1")
    if not row:
        return None
    from db import lieges
    top = lieges.top_title(conn, row[0])
    if top and top != row[1]:
        t = _one(conn, "MATCH (t:TitleNode {id: $t}) RETURN t.tier, t.name", {"t": top})
        if t:
            return (row[0], top, t[0], t[1])
    return row


def _month_ledger(conn, tid):
    return _rows(conn, "MATCH (l:LedgerNode {kind: 'month', title_id: $t}) "
                       "RETURN l.id, l.day, l.net, l.lines "
                       "ORDER BY l.day DESC", {"t": tid})


def _march(conn, frm, to, step=30):
    """Advance the finance pass from day `frm` to `to` in `step`-day jumps, closing and
    reopening the Database between them (the world fold, db/world_fold.py). A jump ==
    day-by-day by the catch-up law; a Database held open through one long jump slows 6-10x
    (uncheckpointed versions; CHECKPOINT is forbidden, Kuzu Law #12)."""
    d = frm
    while d < to:
        d = min(d + step, to)
        fe.daily_pass(conn, d, [])
        if d < to and hasattr(conn, "reopen"):
            conn.reopen()


def section_g(conn):
    print("\nG. monthly sweep — determinism + catch-up equivalence")
    # Commodities waves 2-5: a cog's master drowned in branch A stays dead in
    # the graph (_fin_restore restores state columns, never Character nodes), so
    # branch B rightly picks another master and the cog logs differ. The test is
    # about the sweep's arithmetic, not the sea: no storms for section G.
    from db import cogs as _cogs
    _storms = (_cogs.STORM_PROB_WINTER, _cogs.STORM_PROB_SHOULDER, _cogs.STORM_PROB_CALM)
    _cogs.STORM_PROB_WINTER = _cogs.STORM_PROB_SHOULDER = _cogs.STORM_PROB_CALM = 0.0
    # Likewise a market crime opens a CaseNode, which outlives the restore, and
    # the accused is rightly passed over in the next branch: no crimes in G
    # (market_crimes_probe tests them).
    from db import market_crimes as _mc
    _crimes = _mc.MAX_WEEKLY_CRIMES
    _mc.MAX_WEEKLY_CRIMES = 0
    start = _today_ord(conn)
    fe.daily_pass(conn, start, [])          # prime the cursor
    base = _fin_snapshot(conn)              # later sections' column restore
    file_base = hasattr(conn, "save_file")
    if file_base:
        conn.save_file("g_base")            # G's branch point: the whole world (see the class)
    span = 130                              # four-plus month boundaries

    try:
        # Branch A: day by day.
        for d in range(start + 1, start + span + 1):
            fe.daily_pass(conn, d, [])
            if (d - start) % 30 == 0 and d < start + span and hasattr(conn, "reopen"):
                conn.reopen()   # the world fold (db/world_fold.py): a fresh Database every 30 days
        snap_daily = _fin_snapshot(conn)
        months_struck = len([1 for r in snap_daily["ledger"] if r[3] == "month"])
        check("the sweep strikes monthly accounts", months_struck >= 4,
              f"{months_struck} month accounts")

        # Branch B: one jump from the same base.
        # A jump is NOT chunked here (30-day chunks cross month boundaries a jump does not,
        # by design - the equivalence below is about the single jump); it starts on a fresh
        # Database instead, so branch A's uncheckpointed versions do not slow it.
        if file_base:
            conn.load_file("g_base")
        else:
            _fin_restore(conn, base)
            if hasattr(conn, 'reopen'):
                conn.reopen()
        fe.daily_pass(conn, start + span, [])
        snap_jump = _fin_snapshot(conn)
        # 2026-10-15: diplomacy_state is left out of THIS comparison only. Wave 3's
        # alliances.daily lets the AI offer one alliance at each new MONTH; a day-by-day
        # run crosses four month boundaries and a jump crosses one, by design (a
        # monotonic month cursor), so the offers queued in diplomacy_state differ
        # while every finance column is identical. The determinism check below
        # (jump vs jump) still compares it whole.
        def _no_dip(s):
            s = dict(s)
            s["gs"] = {k: v for k, v in (s.get("gs") or {}).items()
                       if k != "diplomacy_state"}
            return s
        check("catch-up equivalence: daily == jump, byte-identical",
              _snap_bytes(_no_dip(snap_daily)) == _snap_bytes(_no_dip(snap_jump)),
              _snap_diff(_no_dip(snap_daily), _no_dip(snap_jump)))

        # Determinism: the same jump twice.
        if file_base:
            conn.load_file("g_base")
        else:
            if hasattr(conn, 'reopen'):
                conn.reopen()
            _fin_restore(conn, base)
        fe.daily_pass(conn, start + span, [])
        snap_jump2 = _fin_snapshot(conn)
        check("the sweep replays byte-identical",
              _snap_bytes(snap_jump) == _snap_bytes(snap_jump2),
              _snap_diff(snap_jump, snap_jump2))
        if file_base:
            conn.load_file("g_base")
        else:
            _fin_restore(conn, base)
    finally:
        _cogs.STORM_PROB_WINTER, _cogs.STORM_PROB_SHOULDER, _cogs.STORM_PROB_CALM = _storms
        _mc.MAX_WEEKLY_CRIMES = _crimes
        if file_base:
            conn.drop_file("g_base")
    return base, start


def section_h(conn, base, start):
    print("\nH. account arithmetic — wages, tribute, arrears")
    pt = _player_title(conn)
    if not pt:
        check("player title found (skipped: none)", True)
        return
    pid, tid, tier, tname = pt[0], pt[1], pt[2], pt[3]
    fe.daily_pass(conn, start + 40, [])     # at least one month strikes
    led = _month_ledger(conn, tid)
    check("the player's title minted a month account", bool(led))
    # (row: id, day, net, lines) — index 3 is the lines JSON
    lines = json.loads(led[0][3]) if led else []
    from db import finance_model as fm_mod
    tier_n = fm_mod.HOUSEHOLD_TIER.get(tier, 2)
    wages_expected, heads = fe._wage_quota(tier_n)
    # Finances II: the sworn knights are the retinue's line, not the
    # household's — the quota's knight wage comes off the wages line.
    from db import finance_military as fmil
    wages_expected -= fmil.quota_knight_wage(tier_n)
    wages_expected += fe.herald_wage(conn, pid)     # billed only while a herald sits
    wage_lines = [l for l in lines if l["label"].startswith("Wages:")]
    # scarcity v2.15 P3 (wages_pay): the quota is now the FLOOR - named souls in roles the
    # quota counted 0 (chancellor, spymaster, pages, handmaids...) are billed on top - and the
    # bill must equal what reached the named and the common folk, to the penny.
    check("wages line is at least the ROLE_CATALOG quota (less the retinue)",
          bool(wage_lines) and -int(wage_lines[0]["amount"]) >= wages_expected,
          f"{wage_lines} vs {wages_expected}")
    _wb = (fe._load_state(conn).get("wage_book") or {})
    _out = sum(-int(l["amount"]) for l in lines
               if str(l["label"]).startswith(("Wages: the household", "The knights' wages", "Envoys")))
    _in = sum(int(p["paid_d"]) for p in (_wb.get("paid") or [])) + int(_wb.get("folk_d") or 0)
    check("the household, retinue and envoy lines equal what the named and the folk received",
          bool(_wb.get("paid")) and _out == _in, f"lines {_out} vs paid {_in}")
    from db import knights as _knights
    active_ros_h = [
        k for k in _knights.roster(conn, tid)
        if k.get("duty") != "captive"
    ]
    exp_ret_line = -sum(_knights.lance_wage(conn, k["cid"]) for k in active_ros_h)
    ret_lines = [l for l in lines if l["label"].startswith("The knights' wages")]
    check("the retinue is billed on its own line (sum of per-knight lance wages)",
          bool(ret_lines) and int(ret_lines[0]["amount"])
          == exp_ret_line, f"{ret_lines} vs {exp_ret_line}")
    render_lines = [l for l in lines if l["label"].startswith("Render of")]
    trib_lines = [l for l in lines if "Tribute owed" in l["label"]]
    if trib_lines and render_lines:
        coin = int(render_lines[0]["amount"])
        check("tribute is 10% of the coin render",
              abs(int(trib_lines[0]["amount"])) == int(round(coin * fm_mod.TRIBUTE_PCT)),
              f"{trib_lines[0]} vs coin {coin}")
    else:
        check("tribute line present when a liege exists "
              "(skipped: no liege)", True)

    # Arrears: crank wages beyond any render, drain the coffers, run a month.
    _fin_restore(conn, base)
    saved = _set_knob("WAGE_BY_RANK", {"officer": 10_000_000, "skilled": 0,
                                       "low": 0, "garrison": 0,
                                       "courtier": 0, "family": 0})
    conn.execute("MATCH (t:TitleNode {id: $t}) SET t.gold = 10", {"t": tid})
    fe.daily_pass(conn, start + 40, [])
    _unset_knob("WAGE_BY_RANK", saved)
    st = fe._load_state(conn)
    grow = _one(conn, "MATCH (t:TitleNode {id: $t}) RETURN t.gold", {"t": tid})
    check("an unpayable month floors the treasury at zero",
          grow and int(grow[0]) >= 0, str(grow))
    check("and counts a month of arrears",
          int((st.get("arrears") or {}).get(tid, 0)) >= 1,
          str(st.get("arrears")))
    _fin_restore(conn, base)


def section_i(conn, base, start):
    print("\nI. the larder — fills, feeds, and buys grain when thin")
    pt = _player_title(conn)
    if not pt:
        check("player title found (skipped: none)", True)
        return
    tid = pt[1]
    fe.daily_pass(conn, start + 40, [])
    seat = fe._seat_fort(conn, tid)
    if not seat:
        check("seat fort resolves (skipped: none)", True)
        _fin_restore(conn, base)
        return
    lrow = _one(conn, "MATCH (l:LocationNode {id: $id}) RETURN "
                      "coalesce(l.larder, -1)", {"id": seat})
    check("the month touched the seat's larder", lrow and int(lrow[0]) >= 0,
          str(lrow))
    _fin_restore(conn, base)

    # Grain: a household too hungry for any render forces a purchase.
    saved = _set_knob("EAT_DAYS_PER_HEAD_M", 100000)
    fe.daily_pass(conn, start + 40, [])
    _unset_knob("EAT_DAYS_PER_HEAD_M", saved)
    led = _month_ledger(conn, tid)
    lines = json.loads(led[0][3]) if led else []
    grain = [l for l in lines if "Bought grain" in l["label"]]
    lrow = _one(conn, "MATCH (l:LocationNode {id: $id}) RETURN "
                      "coalesce(l.larder, -1)", {"id": seat})
    check("a hungry month buys grain (ledger line)", bool(grain), str(lines)[:200])
    check("and the larder floors at zero", lrow and int(lrow[0]) == 0, str(lrow))
    _fin_restore(conn, base)


def section_j(conn, base, start):
    print("\nJ. the valve — draw, deposit, caps, guards")
    pt = _player_title(conn)
    if not pt:
        check("player title found (skipped: none)", True)
        return
    pid, tid = pt[0], pt[1]
    # The steward snapshot is minted by the first month sweep — strike one
    # so the valve has a steward to notice the over-draw.
    fe.daily_pass(conn, start + 40, [])
    snap = (fe._load_state(conn).get("steward") or {}).get(tid) or {}
    check("the month snapshot resolved a steward",
          bool(snap.get("cid")), str(snap))
    conn.execute("MATCH (t:TitleNode {id: $t}) SET t.gold = 2400", {"t": tid})
    p0 = int(_one(conn, "MATCH (c:Character {id: $p}) RETURN "
                        "coalesce(c.gold, 0)", {"p": pid})[0])

    r = fe.treasury_move(conn, pid, tid, "draw", 240)
    p1 = int(_one(conn, "MATCH (c:Character {id: $p}) RETURN "
                        "coalesce(c.gold, 0)", {"p": pid})[0])
    t1 = int(_one(conn, "MATCH (t:TitleNode {id: $t}) RETURN t.gold",
                  {"t": tid})[0])
    check("a draw moves coin treasury -> purse",
          r.get("ok") and p1 == p0 + 240 and t1 == 2400 - 240,
          f"{r} purse {p0}->{p1} treasury {t1}")
    led = _rows(conn, "MATCH (l:LedgerNode {kind: 'draw', title_id: $t}) "
                      "RETURN l.id", {"t": tid})
    check("the draw is entered in the roll", bool(led))

    r2 = fe.treasury_move(conn, pid, tid, "draw", 999999)
    check("the coffers refuse what they do not hold", not r2.get("ok"), str(r2))
    r3 = fe.treasury_move(conn, pid, "title_not_mine", "draw", 12)
    check("another's seal is refused", not r3.get("ok"), str(r3))

    r4 = fe.treasury_move(conn, pid, tid, "deposit", 60)
    p2 = int(_one(conn, "MATCH (c:Character {id: $p}) RETURN "
                        "coalesce(c.gold, 0)", {"p": pid})[0])
    check("a deposit moves coin purse -> treasury",
          r4.get("ok") and p2 == p1 - 60, f"{r4} purse {p1}->{p2}")

    # The soft cap: draw past 25% of month-start in one month.
    st = fe._load_state(conn)
    stw_cid = ((st.get("steward") or {}).get(tid) or {}).get("cid")
    r5 = fe.treasury_move(conn, pid, tid, "draw", 1500)
    if stw_cid and stw_cid != pid:
        op = _one(conn, "MATCH (a:Character {id: $a})-[o:OPINION_OF]->"
                        "(b:Character {id: $b}) RETURN o.score",
                  {"a": stw_cid, "b": pid})
        check("drawing past the cap costs the steward's regard",
              r5.get("ok") and bool(r5.get("noticed")) and op is not None,
              f"{r5} op={op}")
    else:
        check("cap regard (skipped: the lord is his own steward)", True)
    _fin_restore(conn, base)


def section_k(conn, base, start):
    yrs = int(os.environ.get("SOVEREIGN_PROBE_YEARS", "3"))   # was 10 (user 10-23: too long)
    print(f"\nK. {yrs}-year sim — the anti-inflation bound")
    _fin_restore(conn, base)
    med0 = _median_county_gold(conn)
    # Chunked (2026-10-27): a jump == day-by-day by the catch-up law, and a Database
    # kept open for years of passes slows 6-10x (uncheckpointed versions; Law #12 forbids
    # CHECKPOINT), so advance in 30-day steps and close+reopen between them.
    _target = start + 365 * yrs
    _d = start
    while _d < _target:
        _d = min(_d + 30, _target)
        fe.daily_pass(conn, _d, [])
        if _d < _target and hasattr(conn, 'reopen'):
            conn.reopen()
    med1 = _median_county_gold(conn)
    ratio = (med1 / med0) if med0 else 0.0
    check(f"median county treasury drifts within [0.25x, 4x] over {yrs} years",
          med0 > 0 and 0.25 <= ratio <= 4.0,
          f"median {med0} -> {med1} (x{ratio:.2f})")
    _fin_restore(conn, base)


def section_l(conn):
    print("\nL. market day — the counter (M2)")
    from db import trade_engine as te
    from db.placeholder_generator import OCCUPATIONS

    check("every shop subcategory has a master of trade",
          all(k in OCCUPATIONS for k in tc.SHOP_STOCK),
          str([k for k in tc.SHOP_STOCK if k not in OCCUPATIONS]))
    check("every stocked good is in the catalog",
          all(g in tc.GOODS for stock in tc.SHOP_STOCK.values()
              for g, _ in stock))
    check("every counter that stocks also buys",
          all(k in tc.BUYS for k in tc.SHOP_STOCK))
    ok_bounds = True
    for g in tc.GOODS:
        p = tc.list_price(g, "probe_county", "1066Q2", 1.0)
        if not (1 <= p and 0.6 * tc.good_price(g) <= p <= 1.6 * tc.good_price(g) + 1):
            ok_bounds = False
    check("prices stay near their anchors", ok_bounds)
    p1 = tc.list_price("sword", "cty", "1066Q2", 1.0)
    p2 = tc.list_price("sword", "cty", "1066Q2", 1.0)
    p3 = tc.list_price("sword", "cty", "1067Q2", 1.0)
    check("price deterministic within a quarter", p1 == p2)
    check("price keyed by quarter (may move)", isinstance(p3, int))

    # A synthesized shop on the world copy — visited shops materialize
    # lazily, so the probe brings its own. Test on an ordinary working Tuesday
    # (1066-01-01 is New Year's Day, a full-rest Catholic feast that shutters
    # Blacksmith counters under trade_engine._holy_shut).
    _orig_clk = _one(conn, "MATCH (g:GameState) RETURN g.current_date, g.current_time")
    conn.execute("MATCH (g:GameState) SET g.current_date = $d, g.current_time = $t",
                 {"d": datetime.date(1066, 1, 3), "t": 600})
    try:
        srow = _one(conn, "MATCH (co:LocationNode {type: 'County'})-[:CONTAINS]->(s:LocationNode), "
                          "(t:TitleNode {tier: 'Count'})-[:CAPITAL_LOCATION]->(co) "
                          "WHERE (s.type = 'Settlement' OR s.type = 'Village') AND coalesce(t.gold, 0) >= 100 "
                          "RETURN s.id ORDER BY s.id LIMIT 1") or _one(
                          conn, "MATCH (s:LocationNode) WHERE s.type = 'Settlement' "
                          "OR s.type = 'Village' RETURN s.id ORDER BY s.id LIMIT 1")
        settlement = srow[0] if srow else None
        blob = json.dumps({"charter_subcategory": "Blacksmith",
                           "parent_settlement_id": settlement})
        _create_full(conn, "LocationNode", {"id": "probe_shop", "name": "Probe Forge",
                                            "type": "Structure", "blob": blob})
        _create_full(conn, "Character", {"id": "probe_smith", "name": "Probe Smith", "gold": 5,
                                         "roles": ["Blacksmith"]})
        conn.execute("MATCH (c:Character {id: 'probe_smith'}), "
                     "(n:LocationNode {id: 'probe_shop'}) "
                     "CREATE (c)-[:LOCATED_IN]->(n)")
        pid = _player_title(conn)[0]

        ctxt = te.shop_of(conn, "probe_shop")
        check("the shop seeds a counter", bool(ctxt) and ctxt["shop"]["till"] > 0,
              str(ctxt and ctxt["shop"]))
        check("the master keeps it", ctxt and ctxt["master"]
              and ctxt["master"]["cid"] == "probe_smith")
        smith_gold = int(_one(conn, "MATCH (c:Character {id: 'probe_smith'}) "
                                    "RETURN c.gold")[0])
        lo, hi = tc.MERCHANT_WEALTH[tc.TRADE_WEALTH_CLASS["Blacksmith"]]
        check("the master's purse is raised into his trade's band",
              lo <= smith_gold <= hi, str(smith_gold))

        def purse():
            return int(_one(conn, "MATCH (c:Character {id: $p}) RETURN "
                                  "coalesce(c.gold, 0)", {"p": pid})[0])

        def till():
            return int((te.shop_of(conn, "probe_shop") or {}).get("shop", {})
                       .get("till", 0))

        conn.execute("MATCH (c:Character {id: $p}) SET c.gold = 2400", {"p": pid})
        total0 = purse() + till()
        r = te.buy(conn, pid, "probe_shop", "knife")
        check("a knife is bought", r.get("ok") and r.get("item_id"), str(r))
        check("buying conserves coin (purse+till)", purse() + till() == total0,
              f"{purse()} + {till()} != {total0}")
        iblob = te._item_blob(conn, r["item_id"])
        check("the bought item carries its key and provenance",
              iblob.get("good_key") == "knife"
              and (iblob.get("prov") or {}).get("bought") == "probe_shop")

        r2 = te.sell(conn, pid, "probe_shop", r["item_id"])
        check("and sold back", r2.get("ok"), str(r2))
        check("selling conserves coin (purse+till)", purse() + till() == total0)
        check("selling pays less than buying (the merchant's margin)",
              r2.get("paid_d", 0) < r.get("paid_d", 0),
              f"sold {r2.get('paid_d')} vs bought {r.get('paid_d')}")
        gone = _one(conn, "MATCH (i:ItemNode {id: $i}) RETURN i.id",
                    {"i": r["item_id"]})
        check("a catalog good dissolves into the shelf", gone is None)

        # Till floor: a near-empty till pays what it has, then refuses.
        ctxt = te.shop_of(conn, "probe_shop")
        ctxt["shop"]["till"] = 2
        ctxt["blob"]["shop"] = ctxt["shop"]
        te._save_blob(conn, "probe_shop", ctxt["blob"])
        rb = te.buy(conn, pid, "probe_shop", "sword")
        check("buying still works into a poor till", rb.get("ok"), str(rb))
        ctxt = te.shop_of(conn, "probe_shop")
        ctxt["shop"]["till"] = 0
        ctxt["blob"]["shop"] = ctxt["shop"]
        te._save_blob(conn, "probe_shop", ctxt["blob"])
        rs = te.sell(conn, pid, "probe_shop", rb["item_id"])
        check("an empty till refuses to buy", not rs.get("ok"), str(rs))

        # Hot goods: a witnessed taking is refused at an honest counter.
        conn.execute("MATCH (i:ItemNode {id: $i}) SET i.blob = $b",
                     {"i": rb["item_id"],
                      "b": json.dumps({"good_key": "sword",
                                       "prov": {"public": True}})})
        ctxt = te.shop_of(conn, "probe_shop")
        ctxt["shop"]["till"] = 500
        ctxt["blob"]["shop"] = ctxt["shop"]
        te._save_blob(conn, "probe_shop", ctxt["blob"])
        rh = te.sell(conn, pid, "probe_shop", rb["item_id"])
        check("a hot sword is refused ('a name on it')", not rh.get("ok")
              and "name on it" in str(rh.get("reason", "")), str(rh))

        # Weekly restock: wind the week back, shelves refill, till drifts home.
        ctxt = te.shop_of(conn, "probe_shop")
        ctxt["shop"]["week"] = int(ctxt["shop"]["week"]) - 1
        ctxt["shop"]["stock"]["knife"] = 0
        ctxt["blob"]["shop"] = ctxt["shop"]
        te._save_blob(conn, "probe_shop", ctxt["blob"])
        ctxt2 = te.shop_of(conn, "probe_shop")
        check("the week turns: shelves refill",
              int(ctxt2["shop"]["stock"]["knife"]) >= 3)

        # Haggle day-factors: the challenge band moves today's prices, once.
        n1 = te.note_haggle(conn, "probe_shop", "probe_smith", "success")
        check("a won haggle writes the day's factor",
              n1 is not None and "success" in n1, str(n1))
        view = te.counter_view(conn, pid, "probe_shop")
        knife_now = next(g for g in view["goods"] if g["key"] == "knife")
        # Commodities W1: the counter's list price carries the county's price of
        # the backing commodity (tools), so the haggle moves THAT price.
        base_price = te._retail_list_price(ctxt2, "knife")
        # The panel is the LORD's view: a keeper who knows him charges the gentry rate
        # (inn & arrival W9, 2026-11-12), and the haggle moves THAT price. base_price is
        # the common list price, so the lord's own multiplier is applied here.
        _gm = float(te.shop_of(conn, "probe_shop", lord_cid=pid).get("gentry_mult", 1.0))
        check("the panel's price actually moved",
              knife_now["price_d"] == max(1, int(round(base_price * _gm * 0.85))),
              f"{knife_now['price_d']} vs base {base_price} x gentry {_gm}")
        n2 = te.note_haggle(conn, "probe_shop", "probe_smith", "success")
        check("one haggle a day per counter", n2 == "the day's price already stands")
    finally:
        if _orig_clk:
            conn.execute("MATCH (g:GameState) SET g.current_date = $d, g.current_time = $t",
                         {"d": _orig_clk[0], "t": _orig_clk[1]})


def section_m(conn, base, start):
    print("\nM. the king's geld (M3)")
    pt = _player_title(conn)
    if not pt:
        check("player title found (skipped: none)", True)
        return
    pid, tid = pt[0], pt[1]

    # The first demand introduces itself within ~90 days of the anchor.
    _fin_restore(conn, base)
    for d in range(start + 1, start + 95):
        fe.daily_pass(conn, d, [])
    st = fe._load_state(conn)
    g = st.get("geld") or {}
    fired_or_pending = bool(g.get("pending")) or bool(g.get("fired"))
    _pid2, _top, liege_top, _lh = fe._player_top_and_liege(conn)
    if liege_top:
        check("the first geld introduces itself within 95 days",
              fired_or_pending, str(g)[:160])
    else:
        check("the crown receives no demands (player is top)", True)

    # A forced demand: each answer settles deterministically.
    _fin_restore(conn, base)
    st = fe._load_state(conn)
    _pid3, top_held, liege_top, liege_holder = fe._player_top_and_liege(conn)
    if not liege_top:
        check("geld answers (skipped: player is the crown)", True)
        _fin_restore(conn, base)
        return
    conn.execute("MATCH (t:TitleNode {id: $t}) SET t.gold = 4800", {"t": top_held})
    lg0 = int(_one(conn, "MATCH (t:TitleNode {id: $t}) RETURN "
                         "coalesce(t.gold, 0)", {"t": liege_top})[0])
    st.setdefault("geld", {})["pending"] = {
        "day": start, "amount": 1200, "title": top_held,
        "liege_title": liege_top, "liege": liege_holder or ""}
    fe._save_state(conn, st)
    r = fe.geld_respond(conn, "pay")
    tg = int(_one(conn, "MATCH (t:TitleNode {id: $t}) RETURN t.gold",
                  {"t": top_held})[0])
    lg = int(_one(conn, "MATCH (t:TitleNode {id: $t}) RETURN t.gold",
                  {"t": liege_top})[0])
    check("paying the geld moves coin to the crown",
          r.get("ok") and tg == 4800 - 1200 and lg == lg0 + 1200,
          f"{r} {tg} liege {lg0}->{lg}")
    # R13: purse.transfer writes the ONE ledger line (no second 'geld' CREATE beside it)
    led = _one(conn, "MATCH (l:LedgerNode) WHERE l.title_id = $t AND l.lines CONTAINS 'the king' "
                     "RETURN count(l)", {"t": top_held})
    check("the geld is entered in the roll, as exactly one ledger line", bool(led) and int(led[0]) == 1,
          str(led))

    # Plead: deterministic halving (or not), one attempt only.
    _fin_restore(conn, base)
    st = fe._load_state(conn)
    st.setdefault("geld", {})["pending"] = {
        "day": start, "amount": 1200, "title": top_held,
        "liege_title": liege_top, "liege": liege_holder or ""}
    fe._save_state(conn, st)
    r1 = fe.geld_respond(conn, "plead")
    check("pleading answers once", r1.get("ok") and r1.get("pled") is True,
          str(r1))
    r2 = fe.geld_respond(conn, "plead")
    check("and only once", not r2.get("ok"), str(r2))

    # Squeeze: the flag survives to the next month and raises the render.
    _fin_restore(conn, base)
    st = fe._load_state(conn)
    st.setdefault("geld", {})["pending"] = {
        "day": start, "amount": 60, "title": top_held,
        "liege_title": liege_top, "liege": liege_holder or ""}
    fe._save_state(conn, st)
    conn.execute("MATCH (t:TitleNode {id: $t}) SET t.gold = 2400", {"t": top_held})
    r3 = fe.geld_respond(conn, "squeeze")
    st2 = fe._load_state(conn)
    check("squeezing marks the hundreds", r3.get("ok")
          and bool(st2.get("squeeze")), f"{r3} {st2.get('squeeze')}")

    # Refuse: the crown remembers.
    _fin_restore(conn, base)
    st = fe._load_state(conn)
    st.setdefault("geld", {})["pending"] = {
        "day": start, "amount": 600, "title": top_held,
        "liege_title": liege_top, "liege": liege_holder or ""}
    fe._save_state(conn, st)
    r4 = fe.geld_respond(conn, "refuse")
    st3 = fe._load_state(conn)
    check("refusal stands recorded", r4.get("ok")
          and bool((st3.get("geld") or {}).get("refused")), str(r4))
    if liege_holder:
        op = _one(conn, "MATCH (a:Character {id: $a})-[o:OPINION_OF]->"
                        "(b:Character {id: $b}) RETURN o.score",
                  {"a": liege_holder, "b": pid})
        check("and the king marks it", op is not None, str(op))
    else:
        check("king's regard (skipped: no liege holder)", True)

    # Auto-collection: an ignored demand is collected by the reeve.
    _fin_restore(conn, base)
    st = fe._load_state(conn)
    st.setdefault("geld", {})["pending"] = {
        "day": start - 31, "amount": 240, "title": top_held,
        "liege_title": liege_top, "liege": liege_holder or ""}
    fe._save_state(conn, st)
    conn.execute("MATCH (t:TitleNode {id: $t}) SET t.gold = 2400", {"t": top_held})
    fe.daily_pass(conn, start + 1, [])
    st4 = fe._load_state(conn)
    tg4 = int(_one(conn, "MATCH (t:TitleNode {id: $t}) RETURN t.gold",
                   {"t": top_held})[0])
    check("an ignored demand is collected by the reeve",
          not (st4.get("geld") or {}).get("pending") and tg4 == 2400 - 240,
          f"pending={((st4.get('geld') or {}).get('pending'))} gold={tg4}")

    # Tax hysteresis: the steward binds the new rate from the NEXT account.
    _fin_restore(conn, base)
    r5 = fe.set_tax(conn, pid, tid, "harsh")
    st5 = fe._load_state(conn)
    check("the steward notes the new rate", r5.get("ok")
          and (st5.get("tax_next") or {}).get(tid) == "harsh", str(r5))
    fe.daily_pass(conn, start + 40, [])
    st6 = fe._load_state(conn)
    # (tax_next may hold the NPC rulers' own queued rates - the ruler AI,
    # Realm Statecraft wave 3 - so only the lord's entry must be consumed.)
    check("and it binds at the next account",
          (st6.get("tax") or {}).get(tid) == "harsh"
          and tid not in (st6.get("tax_next") or {}), str(st6.get("tax")))
    _fin_restore(conn, base)


def section_n():
    print("\nN. spoils of war (M4) — the pure sweep")
    from db import war_field as wf
    vals = [wf.spoils_take("probe_war", d, 800, "line") for d in range(1, 60)]
    check("spoils stay within the clamp",
          all(wf.SPOILS_MIN <= v <= wf.SPOILS_MAX for v in vals))
    check("spoils replay identical",
          wf.spoils_take("probe_war", 7, 800, "line")
          == wf.spoils_take("probe_war", 7, 800, "line"))
    l = wf.spoils_take("probe_war", 7, 200, "line")
    c = wf.spoils_take("probe_war", 7, 200, "command")
    r = wf.spoils_take("probe_war", 7, 200, "reserve")
    check("the line takes more than the rear", l > c > r, f"{l} {c} {r}")
    check("even a skirmish pays the floor",
          wf.spoils_take("probe_war", 7, 1, "reserve") == wf.SPOILS_MIN)
    check("the SPOILS table's goods exist in the catalog",
          all(k in tc.GOODS for k, _p in tc.SPOILS))
    check("notable-item odds sum under one",
          sum(p for _k, p in tc.SPOILS) < 1.0)


def section_o(conn):
    print("\nO. silver and sin (M5) — the fence and the round")
    from db import trade_engine as te

    fid = next((f"probe_tavern_{i}" for i in range(80)
                if te.h01(f"fence|probe_tavern_{i}") < tc.FENCE_P), None)
    hid = next((f"probe_tavern_{i}" for i in range(80)
                if te.h01(f"fence|probe_tavern_{i}") >= tc.FENCE_P), None)
    check("both a fence and an honest tavern exist among ids",
          bool(fid) and bool(hid))
    srow = _one(conn, "MATCH (s:LocationNode) WHERE s.type = 'Settlement' "
                      "OR s.type = 'Village' RETURN s.id ORDER BY s.id LIMIT 1")
    settlement = srow[0] if srow else None
    for sid in (fid, hid):
        _create_full(conn, "LocationNode", {
            "id": sid, "name": f"The {sid}", "type": "Structure",
            "blob": json.dumps({"charter_subcategory": "Tavern",
                                "parent_settlement_id": settlement})})
    _create_full(conn, "Character", {"id": "probe_keeper", "name": "Probe Keeper", "gold": 5,
                                     "roles": ["Tavern Keeper"]})
    conn.execute("MATCH (c:Character {id: 'probe_keeper'}), "
                 "(n:LocationNode {id: $f}) CREATE (c)-[:LOCATED_IN]->(n)",
                 {"f": fid})
    pid = _player_title(conn)[0]

    # Ensure the fence tavern's till covers the 30% hot-sword offer regardless of
    # the county Count chest's balance under coin-conservation (same pattern as L).
    f_ctxt = te.shop_of(conn, fid)
    if f_ctxt and int(f_ctxt["shop"].get("till", 0)) < 100:
        f_ctxt["shop"]["till"] = 500
        f_ctxt["blob"]["shop"] = f_ctxt["shop"]
        te._save_blob(conn, fid, f_ctxt["blob"])

    # A hot sword: the fence buys it at 30%, no questions.
    _create_full(conn, "ItemNode", {"id": "probe_hot", "name": "A hot sword", "value": 84,
                                    "bonus": "",
                                    "blob": json.dumps({"good_key": "sword",
                                                        "prov": {"public": True}})})
    conn.execute("MATCH (c:Character {id: $p}), (i:ItemNode {id: 'probe_hot'}) "
                 "CREATE (c)-[:OWNS_ITEM]->(i)", {"p": pid})
    r = te.sell(conn, pid, fid, "probe_hot")
    check("the fence takes hot goods at a vicious discount",
          r.get("ok") and r.get("paid_d") == max(1, int(round(84 * tc.FENCE_RATE))),
          str(r))
    lines = te.master_facts(conn, "probe_keeper", fid)
    check("the fence's keeper knows what he is",
          any("honest counters refuse" in l for l in lines), str(lines)[:200])

    # Stand a round: coin for goodwill, once a day, conserved into the till.
    for i in range(3):
        _create_full(conn, "Character", {"id": f"probe_patron_{i}", "name": f"probe_patron_{i}",
                                         "gold": 2, "is_noble": False})
        conn.execute("MATCH (c:Character {id: $id}), (n:LocationNode {id: $f}) "
                     "CREATE (c)-[:LOCATED_IN]->(n)",
                     {"id": f"probe_patron_{i}", "f": fid})
    conn.execute("MATCH (c:Character {id: $p}) SET c.gold = 240", {"p": pid})
    r2 = te.stand_round(conn, pid, fid)
    check("a round is stood for the room",
          r2.get("ok") and r2.get("heads", 0) >= 3, str(r2))
    op = _one(conn, "MATCH (a:Character {id: 'probe_patron_0'})-[o:OPINION_OF]"
                    "->(b:Character {id: $p}) RETURN o.score", {"p": pid})
    check("the room warms to the giver", op is not None and int(op[0]) >= 1,
          str(op))
    r3 = te.stand_round(conn, pid, fid)
    check("one round a day", not r3.get("ok"), str(r3))


def _median_county_gold(conn):
    vals = sorted(int(r[0]) for r in _rows(
        conn, "MATCH (t:TitleNode {tier: 'Count'}) RETURN coalesce(t.gold, 0)"))
    if not vals:
        return 0
    return vals[len(vals) // 2]


class _ReopenableConn:
    """A Connection whose Database can be closed and reopened under every holder
    (the shape of ruler_ai_probe._ReopenableConn). 2026-10-15: after section G's
    _fin_restore deletes and recreates HAS_MET edges one by one, the first sim
    code to touch HAS_MET in a long run (the ruler AI's council swaps, section K)
    faulted natively (Kuzu 0.11.3, 0xC0000005). A fresh Database after G clears it."""

    def __init__(self, path):
        self.path = path
        self.db = kuzu.Database(path)
        self.real = kuzu.Connection(self.db)

    def execute(self, *a, **k):
        return self.real.execute(*a, **k)

    def __getattr__(self, name):
        return getattr(self.real, name)

    def reopen(self):
        import gc
        self.__dict__.pop("_sov_loc_tree", None)
        self.real.__dict__.pop("_sov_stmt_cache", None)
        gc.collect()
        self.real.close()
        self.db.close()
        self.db = kuzu.Database(self.path)
        self.real = kuzu.Connection(self.db)

    # A WHOLE-WORLD branch point (11-04): _fin_restore puts back columns and edges, never the
    # Character / Title nodes a branch makes or kills (births, deaths, a new house), so two
    # 130-day jumps from one 'restored' base went different ways (souls, names, roles, esteem,
    # corruption all drifted) while two jumps from a FILE copy matched byte for byte. Section G
    # branches from the file.
    def _swap(self, fn):
        import gc
        self.__dict__.pop("_sov_loc_tree", None)
        self.real.__dict__.pop("_sov_stmt_cache", None)
        gc.collect()
        self.real.close()
        self.db.close()
        fn()
        self.db = kuzu.Database(self.path)
        self.real = kuzu.Connection(self.db)

    def _tier3_dir(self):
        from db import generate_on_demand as _god
        t3 = _god._tier3()
        if not t3:
            return None
        db_dir = os.path.abspath(os.path.dirname(self.path))
        t3_abs = os.path.abspath(t3)
        try:
            if os.path.commonpath([db_dir, t3_abs]) != db_dir:
                return None
        except ValueError:
            return None
        return t3_abs

    def save_file(self, tag):
        import shutil
        def _do():
            for ext in ("", ".wal"):
                dst = f"{self.path}.{tag}{ext}"
                if os.path.exists(dst):
                    os.remove(dst)
                if os.path.exists(self.path + ext):
                    shutil.copyfile(self.path + ext, dst)
            # Snapshot tier3 layout files: town_growth draws up to LAYOUT_DRAW_CAP per month
            # into tier3/, so leaving branch A's layouts behind makes branch B draw different towns.
            t3 = self._tier3_dir()
            t3_bak = f"{self.path}.{tag}.tier3"
            if os.path.isdir(t3_bak):
                shutil.rmtree(t3_bak)
            if t3 and os.path.isdir(t3):
                shutil.copytree(t3, t3_bak)
        self._swap(_do)

    def load_file(self, tag):
        import shutil
        def _do():
            for ext in ("", ".wal"):
                if os.path.exists(self.path + ext):
                    os.remove(self.path + ext)
                src = f"{self.path}.{tag}{ext}"
                if os.path.exists(src):
                    shutil.copyfile(src, self.path + ext)
            t3 = self._tier3_dir()
            t3_bak = f"{self.path}.{tag}.tier3"
            if t3 and os.path.isdir(t3):
                shutil.rmtree(t3)
            if t3 and os.path.isdir(t3_bak):
                shutil.copytree(t3_bak, t3)
        self._swap(_do)
        from db import affect as _affect, generate_on_demand as _god, town_growth as _tg, virtues as _virtues
        _virtues.reset_tallies()     # the esteem judge's process-local day memo (OPEN_ITEMS)
        _affect.reset_memo()         # process-local comfort/feel/decay ledgers (feast comfort in G)
        _tg._SLOT_CACHE.clear()      # process-local tier3 house-slot cache
        _god._CASTLE_FEAT.clear()    # process-local tier3 castle-feature cache

    def drop_file(self, tag):
        import shutil
        for ext in ("", ".wal"):
            p = f"{self.path}.{tag}{ext}"
            if os.path.exists(p):
                os.remove(p)
        t3_bak = f"{self.path}.{tag}.tier3"
        if os.path.isdir(t3_bak):
            shutil.rmtree(t3_bak)


def main():
    print("=== finance probe (M0 honest money + M1 the steward's account) ===")
    section_a()

    db_dir = world_paths.db_file()
    print(f"\nworld: {db_dir}")
    conn = _ReopenableConn(db_dir)
    try:
        section_b(conn)
        section_c(conn)
        base, start = section_g(conn)
        conn.reopen()   # a fresh Database after G's HAS_MET churn (see the class)
        section_h(conn, base, start)
        section_i(conn, base, start)
        section_j(conn, base, start)
        section_k(conn, base, start)
        section_l(conn)
        section_m(conn, base, start)
        section_o(conn)
    finally:
        conn.real.close()
        conn.db.close()

    section_d()
    section_e()
    section_f()
    section_n()

    # The identity tripwire: the crank-BOTH era must never return.
    from db.probe_harness import assert_single_identity
    assert_single_identity()

    print(f"\n=== {PASS} passed, {FAIL} failed ===")
    sys.exit(0 if FAIL == 0 else 1)


if __name__ == "__main__":
    main()
