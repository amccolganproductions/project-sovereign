"""The world doctors, declared instead of accumulated.

WHAT WENT WRONG, AND WHY THIS EXISTS
------------------------------------
`main.py` ran ~37 top-level `try/except` blocks at import time — the import of
that module IS the boot — and every epic that changed the shape of a world
appended one more. Nothing gated them, so a brand-new world ran the entire
accumulated history of old-save repairs on data that could not possibly need it.

Measured on `thornfen-4e8fbd`, a world that had never been booted (1742 souls,
80 titles), the first boot cost 51.96s, and three doctors were 91% of it:

    households        25.11s
    rulers+anchors    14.17s
    social-fabric      8.52s

None of those is a repair. They MINT the world — rulers, courts, household
staff, the acquaintance fabric — work world generation never did. The player
paid for it after the forge said "done", staring at a screen that looked hung.

So doctors are declared here with a PHASE and a REVISION:

  BIRTH     — mints world content. Belongs in the forge, under its progress bar.
  MIGRATION — repairs a state only an OLDER world can be in. Gated by revision;
              a world stamped current never runs it again, and a fresh world
              never runs it at all.
  RUNTIME   — genuinely per-process; runs every boot, always.
  WIRING    — configure()/include_router(). NOT registered here: those need
              main.py's own globals (app, the engine handles) and must stay
              where they are.

THE GROUP IS NOT DECORATION
---------------------------
main.py's ruler chain was ONE `try` wrapping nine calls, and that coarse
`except` was doing dependency-barrier duty: if `ensure_rulers` threw, everything
after it was skipped. Give each doctor its own isolation and you lose that —
`ensure_home_anchors` would happily anchor the whole census against a
half-crowned realm, and `home_doctor.audit_and_repair` would then "repair" that
wreck as though it were the truth. Doctors that share a `group` therefore abort
together: the first failure in a group skips the rest of it.
"""
import json
import time

BIRTH = "birth"
MIGRATION = "migration"
RUNTIME = "runtime"
# A MIGRATION that must run before the runtime doctors seat the lord and the
# household stands up in its rooms (main.py runs this band on its own there):
# a keep re-emitted after them would strand everyone placed in its old rooms.
KEEPS = "keeps"

# Bump when a doctor is added that existing worlds must run once. A world whose
# GameState.world_revision is >= this has nothing outstanding.
# 3: facial-hair (every man's sheet gets its beard).
# 4: outfit-values (clothes as values: every living soul's worn set rolled and
#    Character.clothing re-derived from it).
# 5: lover-acquaintance (every lover of the player holds mutual HAS_MET and
#    KNOWS_NAME — netherbyholt's Hawise was his lover and 'not met').
# 6: secrets-to-deeds (Crimes & Punishment C1: Character.secret's JSON list
#    becomes Deeds; the column is emptied and nothing uses it after) and
#    clergy-backfill (church heads, bishops, chaplain liaisons).
# 7: people_and_caps (Military options G2: existing worlds get their people
#    counted and the war engine's strength caps re-snapshotted from them).
# 8: temperament (Realm Statecraft 1.1: living rulers and their heirs, minted
#    traitless, are dealt a temperament; ruler<->ruler first glance redone).
# 9: ruler-matches (Realm Statecraft 3.1: every ruling house's grown kin are
#    matched with the other houses' and its children 6-15 promised, once; it
#    never unmarries anyone and leaves the player's and the liege's own houses
#    to play).
# 10: household-roles (household-roles spec v1: ladies-in-waiting get mistresses
#     and commoner officer kin get their household roles across all keeps).
# 11: glad-deeds (matters epic B4: existing murders, thefts and slanders of an
#     open case or the last year get the beneficiaries deeds.GLAD_RULES name).
# 12: annals (Past as Deeds D4: the record of the past as Deeds). A new world
#     writes it in the forge (population_engine.insert_into_db). An older world
#     gets ONLY the skeleton - births, weddings, deaths, funerals, losses,
#     investitures, all already true in its graph - which is cheap and
#     deterministic; its souls' colour is dealt lazily by annals.ensure_colour
#     at enrichment, and their memories are NOT rewritten (test worlds are
#     rerolled, not repaired).
# 13: houses (heraldry P1a: every noble without a dynasty takes the house his
#     name names; rulers minted by generate_rulers were written with none).
# 14: secret-knowers (a world forged before 10-18 rolled nobody to know its
#     souls' world-gen secrets - _mig_secrets_to_deeds ported only explicit
#     known_to - and one forged 10-18..10-22 never counted the player, lovers
#     or rivals. Rolls the missing knowers; adds only missing edges).
# 15: regard-dupes (main.seed_default_regard wrote FEAR_OF and ATTRACTION_TO
#     again over a first glance's - 3 to 7 souls toward the lord per played
#     world. Each doubled pair keeps ONE edge: the one the point read showed).
# 16: econ-seed (Commodities P0: GameState.econ_state seeded once per county -
#     industries from the durable table, wilderness landmarks and Iron Mines;
#     stores by the world's date; barns from fort larders; settlement
#     market_stock and shop bulk units folded in).
# 17: ruler-meetings (world-titles: rulers have MET the rulers around them -
#     borders, liege, vassals, kin - which no worldgen path ever wrote; the
#     meeting is acquaintance.ensure_has_met, whose first glance carries the
#     political terms; only the ABSENT edges are created).
# 18: threads-to-plots (schemes C1: legacy EventNode drama_thread rows for
#     'feud' and 'poison_plot' migrate onto PlotNode + IN_PLOT; secret
#     poison_plot threads mint plot_begun + reaction-free KNOWS_DEED for
#     existing beat witnesses, while open feuds mint no conspiracy deed).
# 19: lover-origins (bf1031: the Deeds window never said when the lord and his
#     lover became lovers. Every standing IS_LOVER pair of an older world gets
#     its SECRET `lovers_begun` deed, knowers the pair alone; and the lord's
#     lovers leave their traits as a live intimacy would -
#     deeds.intimacy_traits: Against Nature for one sex, Incestuous for close
#     kin - which only worlds forged after b56eb8a5 had. Both idempotent).
ANNALS_REVISION = 12
HOUSES_REVISION = 13
SECRET_KNOWERS_REVISION = 14
REGARD_DUPES_REVISION = 15
ECON_SEED_REVISION = 16
RULER_REGARD_REVISION = 17
PLOTS_MIGRATION_REVISION = 18
LOVER_ORIGINS_REVISION = 19
EXPOSED_SECRETS_REVISION = 20
# 21: inn-chamber-locks (inn-arrival W2a: an inn's guest chamber doors carry an
#     iron lock, locked=true lock_dc=12, as poi_generator now writes them; the
#     renter is handed the key, db/keys.py. Idempotent, a locked door is left).
INN_KEYS_REVISION = 21
# 22: castle-keys (inn-arrival W2b: every locked door inside a keep has its
#     role-rule holders carrying office keys, db/castle_keys.reconcile; the
#     starter kit's flavour "Ring of Household Keys" item is removed - the
#     lord's office keys ARE his ring). Idempotent.
CASTLE_KEYS_REVISION = 22
# 23: holy-fittings (grammar castles never set top-level plan['faith'], and
#     lazily-raised non-Christian towns / diaspora synagogues kept Christian
#     crucifix altars, pews and sanctuary lamps. Heals existing castle chapels
#     and town holy houses to match their faith. Idempotent; Christian realms
#     untouched).
HOLY_FITTINGS_REVISION = 23
# 24: castle-upgrade again (one castle, inside and out, 2026-11-21: plan v12's
#     lofts and raised walks, db/castle_lofts). The doctor had stood at
#     revision 1, so no world stamped since had ever re-emitted a keep on a
#     newer plan. PLAN_SEED_VERSION keeps every layout; the keep is razed and
#     re-emitted, its people re-bedded, then stood in the entrance room. It
#     runs in its own KEEPS band, before the runtime doctors and the seat.
CASTLE_LOFTS_REVISION = 24
# 25: shop-doors (124609: strip windows overlapping doorways across all structures,
#     and upgrade already-raised craft shops in town_shop_plan.SHOP_KINDS
#     missing `shop_plan`). Idempotent.
SHOP_DOORS_REVISION = 25
# 26: crypts-sextons (OI-2136: additive z=-1 Family Crypt rooms in materialized
#     keeps and deterministic Sextons at materialized churches/chapels).
CRYPTS_SEXTONS_REVISION = 26
WORLD_REVISION = CRYPTS_SEXTONS_REVISION


class Doctor:
    """One named pass. `fn` takes (conn) and may raise; the runner isolates."""

    __slots__ = ("name", "phase", "revision", "fn", "group")

    def __init__(self, name, phase, fn, revision=0, group=None):
        self.name = name
        self.phase = phase
        self.fn = fn
        self.revision = revision
        self.group = group

    def __repr__(self):
        return f"<Doctor {self.name} {self.phase} rev={self.revision}>"


# ---------------------------------------------------------------------------
# BIRTH — the three that are 91% of a fresh world's boot, plus their company.
# Each is a thin orchestration over passes that already live in db/; the bodies
# were never the problem, only the fact that they could run nowhere but boot.
# ---------------------------------------------------------------------------

def _birth_schema(conn):
    """Create every boot-lazy table the birth doctors touch, BEFORE they run.

    This is not tidiness, it is the difference between a staffed castle and a
    half-staffed one. `ensure_castle_household` wraps its work in an explicit
    BEGIN TRANSACTION / COMMIT, and somewhere inside it reaches
    `ensure_sleep_assignments`, which calls `sleep_assign.ensure_schema` — and
    in Kuzu **DDL auto-commits**. On a fresh world in the forge, where SLEEPS_AT
    does not exist yet, that CREATE REL TABLE silently ended the household
    transaction, and the COMMIT that followed died with

        [doctor] households skipped: No active transaction for COMMIT.

    after the keep had already been staffed. The boot never hit this because
    world_api.configure creates these tables long before any doctor runs; the
    forge has no such boot. So the forge gets the same courtesy, explicitly.

    The same trap has a second mouth, and it is subtler. Kuzu ROLLS BACK a
    transaction when a statement inside it fails — so a merely *missing column*
    is enough, even when Python catches the error and shrugs. Staffing marks
    souls acquainted, `ensure_has_met` queues each new face for a portrait, and
    that queue lives in `GameState.portrait_queue`: a column the boot creates
    and the forge did not have. Reading it failed, Kuzu rolled the household
    transaction back underneath the code, and the COMMIT came home to nothing —
    after two keeps had reported themselves staffed. Hence portrait_engine
    below, which is not obviously "schema the household needs" until you follow
    that chain.

    Everything here is idempotent and independently guarded: one absent engine
    must not cost the rest their tables.
    """
    for mod, fn in (("db.sleep_assign", "ensure_schema"),
                    ("db.death_engine", "ensure_schema"),
                    ("db.council_engine", "ensure_schema"),
                    ("db.enrich_tier", "ensure_column"),
                    ("portrait_engine", "ensure_column"),
                    ("db.pose_store", "ensure_column"),
                    ("db.door_state", "ensure_column"),
                    ("db.pose_book", "ensure_column"),
                    # Crimes & Punishment C1: the case ledger, then the Deed
                    # store (its CaseNode.deed_id ALTER needs CaseNode).
                    ("db.justice_engine", "ensure_schema"),
                    ("db.deeds", "ensure_schema"),
                    # Character.martial / .stewardship, which the realm
                    # doctor's temperament roll clears.
                    ("db.war_engine", "ensure_schema"),
                    # GameState.knowledge_state (realm knowledge, wave 2):
                    # DDL, so it is made here, before any transaction.
                    ("db.realm_knowledge", "ensure_schema"),
                    # GameState.dungeon_state (the dungeon, wave 2): DDL.
                    ("db.dungeon", "ensure_schema"),
                    ("db.finance_engine", "ensure_schema"),
                    # Character.diplomacy / .intrigue / .learning, cleared by
                    # the same temperament roll.
                    ("db.skills", "ensure_schema"),
                    ("db.plots", "ensure_schema"),
                    # GameState.post_state, ready before the first boot
                    # (harmless: the January account is struck in play).
                    ("db.post_engine", "ensure_schema")):
        try:
            m = __import__(mod, fromlist=["*"])
            getattr(m, fn)(conn)
        except Exception as e:
            print(f"[doctor] schema {mod}.{fn} skipped: {e}")
    try:
        from db.schema import ensure_migrations
        ensure_migrations(conn)
    except Exception as e:
        print(f"[doctor] post-birth migrations skipped: {e}")


def _birth_realm(conn):
    """Every title ruled, every court seated, every named head under a roof.

    Ordering inside here is load-bearing and is the order main.py used. In
    particular `ensure_home_anchors` must precede any household staffing:
    `ensure_startup_households`' fallback reads the player's LOCATED_IN to find
    his fort when the de-jure capital dangles, and that edge does not exist
    until the anchors run.
    """
    from db.generate_rulers import (ensure_noble_matches, ensure_rulers,
                                    ensure_home_anchors, repair_idlike_names)
    from db import council_engine
    council_engine.ensure_schema(conn)   # council_of, before any anchor pass reads it
    # The enrichment tier, before ensure_rulers or any warm pass reads it. Old
    # worlds default every soul to TIER_SPEECH, which is exactly what they
    # already were: thin until spoken to.
    from db import enrich_tier as _enrich_tier
    _enrich_tier.ensure_column(conn)
    ensure_rulers(conn)
    try:
        from db import starting_lineage as _sl
        _sl.ensure_starting_lineage(conn)
    except Exception as exc:
        print(f"[boot] starting lineage skipped: {exc}")
    # The lord's grown brothers and sisters are married into the realm's other
    # houses BEFORE anything is anchored: the doctor seats each mover itself,
    # so the census pass below simply finds them already housed. Its own
    # try/except — a match that cannot be made must never cost the world its
    # anchors, and this doctor shares the 'realm' group with them.
    try:
        ensure_noble_matches(conn)
    except Exception as exc:
        print(f"[boot] noble matches skipped: {exc}")
    # Rulers meet the rulers around them: AFTER the matches (kin ties exist).
    # Own try - a meeting that cannot be made must never cost the world its anchors.
    try:
        from db import ruler_circle
        _made = ruler_circle.meet(conn)
        # the lord's thin circle rulers: queued for the model when a main exists (a boot's
        # migration); the forge has none, so they wait for the first boot (main.py) and say so
        _q = ruler_circle.queue_thin(conn, _made.get("thin"))
        print(f"[ruler_circle] {_made['player']} ruler(s) met the lord at birth; "
              f"{len(_made.get('thin') or [])} thin ({_q} queued, 0 written here: the writing "
              f"door lives in main.py)")
    except Exception as exc:
        print(f"[boot] ruler meetings skipped: {exc}")
    ensure_home_anchors(conn)
    # Guardrail + old-save repair: if any fort tree anchors more souls than a
    # household could be, evict the squatters back to real homes.
    from db import home_doctor
    home_doctor.audit_and_repair(conn)
    repair_idlike_names(conn)
    # The council IS the ruler's own (CK3 rule): claim the legacy world's one
    # court for its true ruler, then make sure the player keeps a full council.
    council_engine.stamp_legacy_council_of(conn)
    council_engine.ensure_player_council(conn)


def _birth_households(conn):
    """The player's and his liege's castles take their full court.

    Every OTHER fort staffs itself on first approach (generate_on_demand), and
    that laziness is deliberate — this is only the two households the intro
    actually walks the player through.
    """
    from db.household_generator import ensure_startup_households
    ensure_startup_households(conn)
    from db import household_roles
    household_roles.doctor_all(conn)
    _birth_estates(conn)
    _raise_fit_seats(conn)
    _restaff_startup_with_locals(conn)
    _birth_kin_web(conn)


def _birth_kin_web(conn):
    """Weave cross-house/town/hamlet/county commoner kin ties once at world birth."""
    try:
        from db import kin_web
        res = kin_web.weave_world(conn)
        if res and res.get("linked"):
            print(f"[doctor] kin-web: woven {res['linked']} cross-house kin link(s) at birth")
    except Exception as exc:
        print(f"[doctor] kin-web skipped: {exc}")


def _restaff_startup_with_locals(conn):
    """Post-raise pass after `_birth_estates` and `_raise_fit_seats`: run
    `household_generator.restaff_with_locals` on startup forts so servants minted
    before their seat town or estate hamlet was raised are swapped with real locals."""
    try:
        from db import household_generator as hg, lieges, workplace
        from db.generate_rulers import _seat_for
        forts = []
        for pid, tid in workplace._rows(
            conn, "MATCH (p:Character)-[:HOLDS_TITLE]->(t:TitleNode) "
                  "WHERE 'Player' IN p.roles RETURN DISTINCT p.id, t.id ORDER BY p.id, t.id"
        ):
            lt = lieges.liege_title_of(conn, pid)
            pairs = [(_seat_for(conn, tid), pid)] + ([(_seat_for(conn, lt), lieges.holder_of(conn, lt))] if lt else [])
            for seat, who in pairs:
                fid = seat if (seat and hg._is_fort(conn, seat)) else (hg._fort_around(conn, who) if who else None)
                if fid and hg._is_fort(conn, fid) and fid not in forts:
                    forts.append(fid)
            for efid in _estate_forts(conn, pid):
                if hg._is_fort(conn, efid) and efid not in forts:
                    forts.append(efid)
        swapped = sum(int(hg.restaff_with_locals(conn, fid) or 0) for fid in forts)
        if swapped:
            print(f"[doctor] households: restaffed {swapped} castle servant(s) with local kin across {len(forts)} fort(s)")
    except Exception as exc:
        print(f"[doctor] restaff-locals skipped: {exc}")


def _estate_forts(conn, pid):
    """(PLAN_ESTATES E9) The forts the intro walks the player through: his seat fort and every fort where
    his living spouse, children, parents or siblings stand (main._spotlight_home_fort's rule: the soul's
    Fortification, or the one holding the place he is in; homeless kin fall to his seat). Sorted ids."""
    def rows(q, p=None):
        r = conn.execute(q, p or {})
        out = []
        while r.has_next():
            out.append(r.get_next())
        return out
    kin = set()
    for q in ("MATCH (a:Character {id: $p})-[:MARRIED_TO]-(b:Character) RETURN b.id",
              "MATCH (a:Character {id: $p})-[:IS_PARENT_OF]->(b:Character) RETURN b.id",
              "MATCH (b:Character)-[:IS_PARENT_OF]->(a:Character {id: $p}) RETURN b.id",
              "MATCH (b:Character)-[:IS_PARENT_OF]->(:Character {id: $p}) "
              "MATCH (b)-[:IS_PARENT_OF]->(s:Character) RETURN s.id"):
        kin.update(r[0] for r in rows(q, {"p": pid}))
    kin.discard(pid)
    forts = set()
    import player_api
    _tid, cap = player_api.primary_seat(conn, pid)
    if cap:
        r = rows("MATCH (c:LocationNode {id: $id}) RETURN c.type", {"id": cap})
        if r and r[0][0] == "Fortification":
            forts.add(cap)
        else:
            f = rows("MATCH (c:LocationNode {id: $id})-[:CONTAINS]->(f:LocationNode) "
                     "WHERE f.type = 'Fortification' RETURN f.id ORDER BY f.id LIMIT 1", {"id": cap})
            if f:
                forts.add(f[0][0])
    for k in sorted(kin):
        r = rows("MATCH (c:Character {id: $k})-[:LOCATED_IN]->(l:LocationNode) "
                 "WHERE coalesce(c.is_dead, false) = false RETURN l.id, l.type", {"k": k})
        if not r:
            continue
        lid, lt = r[0]
        if lt == "Fortification":
            forts.add(lid)
        else:
            f = rows("MATCH (f:LocationNode)-[:CONTAINS*1..2]->(x:LocationNode {id: $id}) "
                     "WHERE f.type = 'Fortification' RETURN f.id ORDER BY f.id LIMIT 1", {"id": lid})
            if f:
                forts.add(f[0][0])
    return sorted(forts)


def _birth_estates(conn):
    from db import estate
    try:
        return _birth_estates_run(conn)
    finally:
        estate._stop_worker()


def _birth_estates_run(conn):
    """(PLAN_ESTATES E9) Estates built at world gen, while the CPU is free: the player's own seat fort and every
    fort his living kin stand in (the intro slides move to them). estate.ensure takes only a lone ESTATE-marked
    fort (ESTATE_RULE >= 2 at the forge: with the rule at 1 it answers None at once, nothing built, no cost) and
    calls the household and the castle plan itself; idempotent. A failure is logged and skipped - it never blocks
    world gen (the fort keeps today's grounds and is tried again at first need)."""
    import time
    from db import estate
    try:
        res = conn.execute("MATCH (c:Character) WHERE 'Player' IN c.roles RETURN c.id ORDER BY c.id LIMIT 1")
        pid = res.get_next()[0] if res.has_next() else None
        if not pid:
            return
        forts = _estate_forts(conn, pid)
    except Exception as exc:
        print(f"[estate] birth: kin forts not read ({type(exc).__name__}: {exc})")
        return
    t0, built = time.time(), 0
    for i, fid in enumerate(forts):
        t1 = time.time()
        try:
            out = estate.ensure(conn, fid)
        except Exception as exc:
            print(f"[estate] birth: {fid} failed ({type(exc).__name__}: {exc})")
            continue
        if out == "built":
            built += 1
            print(f"[estate] birth: {fid} built in {time.time() - t1:.1f}s ({i + 1}/{len(forts)})")
        if out == "cached":      # (E8b: a build peoples its hamlet in estate._commit; one built before is reconciled
            estate.hamlet_hook(conn, fid)   # here - also when a hamlet place stands and the layout rolls none - one writer)
    if built:
        print(f"[estate] birth: {built} estate(s) in {time.time() - t0:.1f}s")


def _raise_fit_seats(conn):
    """(PLAN_FIT F0-2) The player's own seat town in a fit world: the forge left it unraised
    (`fit_birth_raise`), for its castle - which needs the household minted just above - comes
    first. Fitted round its castle, then its charter buildings and rooms raised (no row-house lot
    beyond them, as the forge) and only their HOUSES peopled: Function buildings stay empty until
    first entry, as the forge leaves them (the clergy and sheriff doctors, later, stamp their
    heads). Here, BEFORE the clergy, sheriffs and reeves doctors: the reeve's home is the largest
    of these houses (reeves._home_target). The castle hired its locals before this town had any
    (household_generator._local_candidates): from the county's other places, same head count.
    A failed fit falls back to the square (castle_fit.fit_fort); a failed raise kills nothing.
    Re-runnable (review A6): a raise cut short is finished - only houses still unpeopled are peopled -
    and a finished one is stamped (`fit_birth_raise` 2) so a later run never refills a house emptied in play.
    Its holy houses are furnished by the county's faith as the forge's (population_engine.holy_fittings_rename)."""
    from db import castle_fit
    from db import generate_on_demand as god
    from db import religion
    from db import town_plots
    res = conn.execute("MATCH (s:LocationNode) WHERE s.type IN ['Settlement', 'Village'] "
                       "AND s.blob CONTAINS 'fit_birth_raise' RETURN s.id, s.blob ORDER BY s.id")
    seats = []
    while res.has_next():
        seats.append(res.get_next())
    for tid, blob in seats:
        try:
            blob = json.loads(blob or "{}")
            if blob.get("fit_birth_raise") == 2:
                continue                                    # raised already (a re-run)
            castle_fit.fit_town(conn, tid)
            god._ensure_charter_layout(conn, tid, populate=False)
            cid = conn.execute("MATCH (c:LocationNode)-[:CONTAINS]->(s:LocationNode {id: $id}) "
                               "RETURN c.id ORDER BY c.id", {"id": tid})
            if cid.has_next():
                from db.population_engine import holy_fittings_rename   # (the forge's; loaded only for a seat)
                cid = cid.get_next()[0]
                holy_fittings_rename(conn, cid, religion.county_faith(conn, cid))
            shut = town_plots.unrefillable(conn, tid)
            empty = set(god._unpeopled_structures(conn, tid))
            date = god._current_game_date(conn)
            for st in god.existing_structures(conn, tid):
                b = st["blob"]
                if st["id"] not in empty or st["id"] in shut or b.get("charter_category") != "Residential":
                    continue
                conn.execute("BEGIN TRANSACTION")           # a house a transaction, as raise_town
                try:
                    god._populate_structure(conn, st["id"], "Residential", b.get("charter_subcategory", ""),
                                            date, seed_key=f"{st['id']}|people")
                    conn.execute("COMMIT")
                except Exception:
                    conn.execute("ROLLBACK")
                    raise
            with town_plots._guard():                       # (the blob re-read: the fit wrote it; outside a txn)
                b = town_plots._blob(conn, tid)
                if b.get("fit_birth_raise") == 1:           # (never a blob that failed to parse)
                    b["fit_birth_raise"] = 2
                    conn.execute("MATCH (s:LocationNode {id: $id}) SET s.blob = $b", {"id": tid, "b": json.dumps(b)})
        except Exception as exc:
            print(f"[doctor] seat town {tid} not raised at birth ({type(exc).__name__}: {exc})")


def _rt_home_anchors(conn):
    """Every living soul under a roof, on every boot (home_probe H1a/H4a).
    The realm doctor's anchor pass runs BEFORE the households doctor, and a
    placeholder household minted after it (the seat towns raised at birth,
    or a town peopled in play) leaves its linking kin - the common ancestor
    and a cousin's parent, placeholder_generator 'connection' souls - alive
    with no LOCATED_IN: kin the player could hear of who live nowhere
    (holloway-b56ab6: 200 of them). ensure_home_anchors is idempotent and
    deterministic (the census draw is a pure function of the id); a fully
    anchored world costs one read. Before home-ids, which backfills theirs."""
    try:
        # Cheap gate first (review round 2): ensure_home_anchors builds the whole home context
        # (hundreds of reads), so run it only when a living soul really has no roof. Set
        # difference in Python, not a correlated EXISTS (Kuzu Law).
        def _ids(q):
            res = conn.execute(q)
            out = set()
            while res.has_next():
                out.add(res.get_next()[0])
            return out
        living = _ids("MATCH (c:Character) WHERE coalesce(c.is_dead, false) = false RETURN c.id")
        housed = _ids("MATCH (c:Character)-[:LOCATED_IN]->(:LocationNode) RETURN DISTINCT c.id")
        if not (living - housed):
            return
        from db.generate_rulers import ensure_home_anchors
        ensure_home_anchors(conn)
    except Exception as exc:
        print(f"[doctor] home-anchors skipped: {exc}")


def _rt_home_ids(conn):
    """The birth households are minted AFTER the realm doctor's home_id backfill
    (generate_rulers.ensure_home_anchors, Phase 4), and not every mint path
    stamps home_id beside its LOCATED_IN edge (home_probe H1b, 10-27:
    northwatchmoor-81ea56 carried 137 castle staff with an anchor and no home).
    Same rule as Phase 4: a soul's durable home is where he is anchored.
    RUNTIME, not a migration: the mint path that leaves it blank is not found
    yet, so a saved world can gain such souls in play, and one read is cheap
    when nothing is missing. The player's feet are move_engine's, never a home."""
    try:
        by_loc = {}
        res = conn.execute(
            "MATCH (c:Character)-[:LOCATED_IN]->(l:LocationNode) "
            "WHERE coalesce(c.home_id, '') = '' AND NOT 'Player' IN c.roles "
            "RETURN c.id, l.id")
        while res.has_next():
            cid, lid = res.get_next()
            by_loc.setdefault(lid, []).append(cid)
        for lid, cids in sorted(by_loc.items()):
            for i in range(0, len(cids), 500):
                conn.execute(
                    "MATCH (c:Character) WHERE c.id IN $ids "
                    "SET c.home_id = $lid", {"lid": lid, "ids": cids[i:i + 500]})
        n = sum(len(v) for v in by_loc.values())
        if n:
            print(f"[doctor] home-ids: {n} anchored soul(s) given the home "
                  f"they stand in ({len(by_loc)} place(s))")
    except Exception as exc:
        print(f"[doctor] home-ids skipped: {exc}")


def _rt_workplace_homes(conn):
    """Idempotent runtime boot heal: 1) backfill WORKS_AT for live-in staff; 2) move Market
    Wardens/Apprentices off Market/Market Ground into real houses; 3) house Traders off bare
    Settlements, heal foreign-Inn home_id corruption while Visiting, and upgrade bare WORKS_AT."""
    try:
        from db import econ, journey_runtime, merchant_travel as mt, workplace
        if not workplace.ensure_schema(conn):
            return
        rows, existing_wp = workplace._rows, workplace.bulk_workplaces(conn)
        n_wp = n_mw = n_tr = 0
        _non = {"Resident", "Household", "Noble", "Player", "Visiting"}
        for pat in ("(p:LocationNode)-[:CONTAINS]->(b:LocationNode)<-[:LOCATED_IN]-(c:Character)",
                    "(p:LocationNode)-[:CONTAINS]->(b:LocationNode)-[:CONTAINS]->(:LocationNode)<-[:LOCATED_IN]-(c:Character)"):
            for cid, roles, hid, bid, bname, raw in rows(
                conn, f"MATCH {pat} WHERE p.type <> 'Fortification' AND b.type = 'Structure' "
                      "AND coalesce(c.is_dead, false) = false AND coalesce(c.is_noble, false) = false "
                      "AND NOT 'Player' IN c.roles RETURN c.id, c.roles, coalesce(c.home_id, ''), b.id, b.name, b.blob ORDER BY c.id, b.id"):
                cid_s, bid_s, rlist = str(cid), str(bid), list(roles or [])
                if cid_s in existing_wp or "Visiting" in rlist or (hid and str(hid) != bid_s):
                    continue
                bl = workplace._blob(raw)
                sub = str(bl.get("charter_subcategory") or bname or "")
                if (bl.get("charter_category") == "Residential" or sub in workplace.RESIDENTIAL_SUBCATS
                        or sub == "Keep" or str(bl.get("kind") or "") == "Keep" or str(bname or "").startswith("Keep")):
                    continue
                if trole := next((x for x in rlist if x not in _non), ""):
                    workplace.set_workplace(conn, cid_s, bid_s, role=trole); existing_wp[cid_s] = bid_s; n_wp += 1
        _is_mkt_t = lambda t: bool(t) and (str(t[1] or "") in ("Market", "Market Ground") or workplace._blob(t[2]).get("charter_subcategory") == "Market")
        mw_rows = rows(
            conn, "MATCH (c:Character) WHERE coalesce(c.is_dead, false) = false AND ("
                  "'Market Warden' IN c.roles OR \"Market Warden's Apprentice\" IN c.roles OR "
                  "\"Market Warden's Hand\" IN c.roles) RETURN c.id, c.roles, coalesce(c.home_id, '') ORDER BY c.id")
        if mw_rows:
            mw_ids = [str(r[0]) for r in mw_rows]
            mw_loc, mw_bed = {}, {}
            for r in rows(conn, "MATCH (c:Character)-[:LOCATED_IN]->(l:LocationNode) WHERE c.id IN $ids RETURN c.id, l.id, l.name, l.blob ORDER BY c.id, l.id", {"ids": mw_ids}):
                mw_loc.setdefault(str(r[0]), (str(r[1]), r[2], r[3]))
            for r in rows(conn, "MATCH (c:Character)-[:SLEEPS_AT]->(l:LocationNode) WHERE c.id IN $ids RETURN c.id, l.id, l.name, l.blob ORDER BY c.id, l.id", {"ids": mw_ids}):
                mw_bed.setdefault(str(r[0]), (str(r[1]), r[2], r[3]))
            h_ids = sorted({str(r[2]) for r in mw_rows if r[2]})
            mw_hom = {str(r[0]): (str(r[0]), r[1], r[2]) for r in (rows(
                conn, "MATCH (l:LocationNode) WHERE l.id IN $ids RETURN l.id, l.name, l.blob", {"ids": h_ids}) if h_ids else [])}
            for cid, roles, hid in mw_rows:
                cid_s, rlist = str(cid), list(roles or [])
                lr, br, hr = mw_loc.get(cid_s), mw_bed.get(cid_s), mw_hom.get(str(hid)) if hid else None
                ref = lr if _is_mkt_t(lr) else (br if _is_mkt_t(br) else (hr if _is_mkt_t(hr) else None))
                if not ref:
                    continue
                cur = mkt_id = ref[0]; sid = ""
                for _ in range(3):
                    pr = rows(conn, "MATCH (p:LocationNode)-[:CONTAINS]->(l:LocationNode {id: $id}) RETURN p.id, p.type, p.name, p.blob ORDER BY p.id LIMIT 1", {"id": cur})
                    if not pr: break
                    cur, ptype, pname, pblob = str(pr[0][0]), str(pr[0][1] or ""), str(pr[0][2] or ""), pr[0][3]
                    if ptype == "Structure" and (pname == "Market" or workplace._blob(pblob).get("charter_subcategory") == "Market"):
                        mkt_id = cur
                    elif ptype in ("Settlement", "Village", "Hamlet"):
                        sid = cur; break
                wrole = next((x for x in rlist if "Market Warden" in x), "Market Warden")
                workplace.set_workplace(conn, cid_s, mkt_id, role=wrole); existing_wp[cid_s] = mkt_id
                house_id, _ = workplace.pick_residential_house(conn, sid, prefer_empty=False, seed_key=f"mw|{cid_s}")
                if house_id:
                    workplace.anchor_home(conn, cid_s, house_id, assign_bed=True); n_mw += 1
                elif _is_mkt_t(br):
                    conn.execute("MATCH (c:Character {id: $c})-[r:SLEEPS_AT]->(:LocationNode) DELETE r", {"c": cid_s})
        tr_rows = rows(conn, "MATCH (c:Character) WHERE coalesce(c.is_dead, false) = false AND ("
                             "'Merchant' IN c.roles OR 'Shipmaster' IN c.roles OR 'Carter' IN c.roles) "
                             "RETURN c.id, c.roles, coalesce(c.home_id, '') ORDER BY c.id")
        if tr_rows:
            econ_st, true_home, cart_fort, staying = econ.load(conn) or {}, {}, {}, set()
            for sid, cids in (econ_st.get("merchants") or {}).items():
                for x in (cids or ()): true_home[str(x)] = str(sid)
            for x, st in (econ_st.get("merchant_stays") or {}).items():
                if isinstance(st, dict):
                    staying.add(str(x))
                    if st.get("home_sid"): true_home[str(x)] = str(st["home_sid"])
            for sid, ent in (econ_st.get("ship_masters") or {}).items():
                xs = ent if isinstance(ent, list) else (list(ent.get("merchant") or ()) + ([ent["outland"]] if isinstance(ent, dict) and ent.get("outland") else []))
                for x in xs: true_home.setdefault(str(x), str(sid))
            for rec in (econ_st.get("carts") or {}).values():
                if isinstance(rec, dict) and rec.get("carter"):
                    xc = str(rec["carter"])
                    if rec.get("home_sid"): true_home[xc] = str(rec["home_sid"])
                    if rec.get("home_fort"): cart_fort[xc] = str(rec["home_fort"])
            away = staying | journey_runtime.travelling_cids(mt._journeys(conn))
            locs = {str(r[0]): (str(r[1]), str(r[2] or "")) for r in rows(
                conn, "MATCH (c:Character)-[:LOCATED_IN]->(l:LocationNode) WHERE c.id IN $ids RETURN c.id, l.id, l.type",
                {"ids": [str(r[0]) for r in tr_rows]})}
            tr_info, home_sids = [], set()
            for cid, roles, hid in tr_rows:
                cid_s, rlist, hid_s = str(cid), list(roles or []), str(hid or "")
                trole = next((x for x in ("Merchant", "Shipmaster", "Carter") if x in rlist), "Merchant")
                cur_loc, cur_lt = locs.get(cid_s, ("", ""))
                is_away = (cid_s in away) or ("Visiting" in rlist) or (cur_lt in ("Road", "Sea", "SeaLane"))
                home_sid = true_home.get(cid_s) or (cur_loc if (cur_lt in ("Settlement", "Village", "Hamlet") and not is_away) else "")
                if home_sid:
                    home_sids.add(home_sid)
                    tr_info.append((cid_s, trole, hid_s, cur_loc, is_away, home_sid))
            res_by_sid, wp_by_sid = {}, {}
            if home_sids:
                for sid_r, bid_r, bname_r, bblob_r in rows(
                    conn, "MATCH (s:LocationNode)-[:CONTAINS]->(b:LocationNode) WHERE s.id IN $sids AND b.type = 'Structure' "
                          "RETURN s.id, b.id, b.name, b.blob ORDER BY s.id, b.id", {"sids": sorted(home_sids)}):
                    bl = workplace._blob(bblob_r)
                    if bl.get("plot_state") in ("burnt", "fallen"):
                        continue
                    sid_k, bid_k = str(sid_r), str(bid_r)
                    sub = str(bl.get("charter_subcategory") or bname_r or "")
                    if bl.get("charter_category") == "Residential" or sub in workplace.RESIDENTIAL_SUBCATS:
                        res_by_sid.setdefault(sid_k, set()).add(bid_k)
                    for key in (sub, str(bname_r or "")):
                        if key in ("Market", "Docks", "Stables"):
                            wp_by_sid.setdefault(sid_k, {}).setdefault(key, bid_k)
            for cid_s, trole, hid_s, cur_loc, is_away, home_sid in tr_info:
                res_set = res_by_sid.get(home_sid, ())
                valid_home = bool(hid_s and hid_s in res_set)
                if not valid_home:
                    house_id = (workplace.pick_residential_house(conn, home_sid, prefer_empty=False, seed_key=f"trader|{cid_s}")[0]
                                if res_set else None)
                    if house_id:
                        if is_away: conn.execute("MATCH (c:Character {id: $c}) SET c.home_id = $h", {"c": cid_s, "h": house_id})
                        else: workplace.anchor_home(conn, cid_s, house_id, assign_bed=True)
                        n_tr += 1
                    elif hid_s != home_sid:
                        conn.execute("MATCH (c:Character {id: $c}) SET c.home_id = $h", {"c": cid_s, "h": home_sid}); n_tr += 1
                elif not is_away and cur_loc == home_sid:
                    workplace.anchor_home(conn, cid_s, hid_s, assign_bed=True); n_tr += 1
                wps = wp_by_sid.get(home_sid, {})
                wp_pref = (wps.get("Market") if trole == "Merchant"
                           else wps.get("Docks") if trole == "Shipmaster"
                           else (wps.get("Stables") or cart_fort.get(cid_s)))
                cur_wp = existing_wp.get(cid_s, "")
                if not cur_wp or (cur_wp == home_sid and wp_pref and wp_pref != home_sid):
                    wp_t = wp_pref or home_sid
                    workplace.set_workplace(conn, cid_s, wp_t, role=trole); existing_wp[cid_s] = wp_t; n_wp += 1
        if n_wp or n_mw or n_tr:
            print(f"[doctor] workplace-homes: {n_wp} WORKS_AT, {n_mw} market warden(s), {n_tr} trader(s) healed")
    except Exception as exc:
        print(f"[doctor] workplace-homes skipped: {exc}")


_HOUSE_LIVERY_KEY = "_house_livery_v"
_HOUSE_LIVERY_VERSION = 1


def _house_livery_done(conn):
    from db import outfit_store as OS
    if not OS.has_column(conn, "GameState", "outfits"):
        return False
    try:
        res = conn.execute(
            "MATCH (g:GameState) RETURN coalesce(g.outfits, '') ORDER BY g.id LIMIT 1")
        raw = res.get_next()[0] if res.has_next() else ""
        if not raw or _HOUSE_LIVERY_KEY not in raw:
            return False
        data = json.loads(raw)
        return isinstance(data, dict) and int(data.get(_HOUSE_LIVERY_KEY) or 0) >= _HOUSE_LIVERY_VERSION
    except Exception:
        return False


def doctor_house_livery(conn, *, force=False):
    """One-time latched boot doctor (Epic 2.5): apply house/employer livery via
    outfit_store.apply_livery for living already-dressed nobles/retainers/knights/guards
    wearing heraldic garments without pattern=='heraldic'. Never mutates Structure.blob;
    warm boots skip in <1 ms once latched."""
    from db import outfit_store as OS, outfit_values as OV
    if not OS.outfit_ready(conn):
        return 0
    if not force and _house_livery_done(conn):
        return 0
    dead_clause = ("AND coalesce(c.is_dead, false) = false "
                   if OS.has_column(conn, "Character", "is_dead") else "")
    garment_clause = " OR ".join(
        f"c.outfit CONTAINS '\"{g}\"'" for g in sorted(OV.HERALDIC_GARMENTS))
    rows = OS._rows(
        conn,
        f"MATCH (c:Character) WHERE coalesce(c.outfit, '') <> '' {dead_clause}"
        f"AND ({garment_clause}) RETURN c.id, c.outfit ORDER BY c.id",
    )
    cands = {}
    for cid, raw in rows:
        try:
            rec = json.loads(raw) if raw else None
        except (TypeError, ValueError):
            continue
        worn = rec.get("worn") if isinstance(rec, dict) else None
        if not isinstance(worn, dict):
            continue
        if any(isinstance(inst, dict) and inst.get("g") in OV.HERALDIC_GARMENTS
               and inst.get("pattern") != "heraldic" for inst in worn.values()):
            cands[str(cid)] = worn
    updated = 0
    if cands:
        lctx = OS.livery_contexts_of(conn, sorted(cands))
        if not lctx:
            has_any_arms = False
            try:
                if OS.has_table(conn, "House"):
                    r_h = conn.execute("MATCH (h:House) WHERE coalesce(h.arms, '') <> '' RETURN h.id ORDER BY h.id LIMIT 1")
                    has_any_arms = r_h.has_next()
                if not has_any_arms and OS.has_column(conn, "TitleNode", "arms"):
                    r_t = conn.execute("MATCH (t:TitleNode) WHERE coalesce(t.arms, '') <> '' RETURN t.id ORDER BY t.id LIMIT 1")
                    has_any_arms = r_t.has_next()
            except Exception:
                has_any_arms = False
            if not has_any_arms:
                return 0
        for cid in sorted(lctx):
            if not (lctx[cid] or {}).get("arms"):
                continue
            try:
                after = OS.apply_livery(conn, cid)
                if isinstance(after, dict) and after.get("worn") != cands[cid]:
                    updated += 1
            except Exception as exc:
                print(f"[doctor] house-livery skipped for {cid}: {exc}")
    try:
        OS.ensure_column(conn)
        meta = OS._load(conn)
        if not isinstance(meta, dict):
            meta = {}
        meta[_HOUSE_LIVERY_KEY] = _HOUSE_LIVERY_VERSION
        OS._save(conn, meta)
    except Exception as exc:
        print(f"[doctor] house-livery latch skipped: {exc}")
    if updated:
        print(f"[doctor] house-livery: applied house/employer livery to {updated} soul(s)")
    return updated


def _rt_kin_web(conn):
    """Idempotent boot doctor: weave commoner kin web once on existing saves; warm boots skip in < 1 ms."""
    try:
        from db import kin_web
        res = kin_web.weave_world(conn)
        if res and res.get("linked"):
            print(f"[doctor] kin-web: woven {res['linked']} cross-house kin link(s)")
    except Exception as exc:
        print(f"[doctor] kin-web skipped: {exc}")


def _birth_social_fabric(conn):
    """Kin know kin, and a household knows the faces it lives beside."""
    from db.acquaintance import ensure_social_fabric_met
    ensure_social_fabric_met(conn)


def _birth_clergy(conn):
    """The church court's people (Crimes & Punishment, db/clergy_gen.py): a
    church head per county and a bishop per city, for the faiths that keep a
    church court, plus the court chaplains' liaison links. AFTER the faiths are
    painted (the county's faith decides whether it has a head at all) and after
    the realm and households have seated the courts whose chaplains it links;
    BEFORE `dress`, so the new placeholders are dressed with the rest. Birth
    only: an older world gets its clergy from a MIGRATION doctor when one is
    registered (it needs a WORLD_REVISION bump)."""
    from db import clergy_gen
    made = clergy_gen.ensure_church_clergy(conn)
    print(f"[clergy] {made['heads']} church heads, {made['bishops']} bishops, "
          f"{made['liaisons']} chaplain liaisons")


def _birth_sheriffs(conn):
    """The shire's chair (Crimes & Punishment C7, db/shire_session.py): one
    placeholder SHERIFF per county, an officer of the liege, stamped at the
    county town's Town Hall (or the settlement while the town is unbuilt) and
    fleshed out on approach. After `clergy`, before `dress`, so he is dressed
    with the rest. Idempotent. A world already stamped current that predates
    it needs no doctor: shire_session.sheriff_of stamps lazily on first ask."""
    from db import shire_session
    made = shire_session.ensure_sheriffs(conn)
    print(f"[shire] {made} sheriffs stamped")


def _birth_reeves(conn):
    """Every settlement's and village's head (db/reeves.py): one placeholder
    Reeve per Town or Village and Mayor per City, wired by a HEADS edge. After
    `sheriffs`, before `dress`, so the reeves are dressed with the rest.
    Idempotent. A world made before tonight needs no migration doctor or
    WORLD_REVISION bump: reeves.reeve_of(conn, sid, create=True) stamps lazily
    on first ask, exactly as shire_session.sheriff_of does for old worlds."""
    from db import reeves
    made = reeves.ensure_reeves(conn)
    print(f"[reeves] {made} reeves stamped")


def _dress_everyone(conn, tag):
    """Every LIVING soul without outfit values gets its worn set rolled from
    who it is (sex, age, station, faith, office) and worn through
    outfit_store.wear() — the one writer, which re-derives Character.clothing
    from the values. The columns first (DDL, and a doctor runs in no
    transaction), then per-row auto-commit writes like
    physique.ensure_facial_hair. Idempotent: a dressed soul is never
    re-rolled."""
    try:
        from db.schema import ensure_migrations
        ensure_migrations(conn)
    except Exception as e:
        print(f"[doctor] {tag}: migrations skipped: {e}")
    from db import outfit_store
    dressed = outfit_store.dress_all_undressed(conn)
    if dressed:
        print(f"[outfit] {tag}: dressed {dressed} souls from their values")


def _birth_dress(conn):
    """The forge dresses every soul it made before the world is stamped —
    after the realm and the households, so the courts they mint are dressed
    too. A soul minted later (the lord's attendant, a birth, a hired hand) is
    dressed at its own mint (placeholder_generator / ensure_dressed)."""
    _dress_everyone(conn, "birth")


def _birth_stars(conn):
    """Star the inner circle — kin, sworn council, page.

    Runs AFTER the council exists. player_api.configure() also calls this, ~230
    lines earlier in boot and before there is a council to star, so that early
    call can only ever catch blood kin. Idempotent (star_seeded guards each
    soul, so a hand-unstar sticks), but not free: each call walks every living
    soul's familiarity tier before the guard applies.
    """
    from db.idle_engine import seed_inner_circle_stars
    seed_inner_circle_stars(conn)


# ---------------------------------------------------------------------------
# MIGRATION — each repairs a state only an OLDER world can be in.
#
# On a fresh world every one of these is a proven no-op, and yet each still ran
# a full table scan looking for damage that could not exist. Together they are
# under a second, so this is not where the time went — it is where the ROT went.
# Unconditional and ungated, they were free to add, and there were eight before
# anyone counted. Now a world stamped current skips them outright and the next
# one costs a line here instead of a line in the boot.
# ---------------------------------------------------------------------------

def _mig_physique(conn):
    """Every soul gets a body: the physique column + deterministic backfill."""
    from db import physique as physique_mod
    bodied = physique_mod.ensure_physique(conn)
    if bodied:
        print(f"[physique] doctor: rolled bodies for {bodied} souls")


def _mig_facial_hair(conn):
    """Every man's sheet gets its facial hair: the style stamped once from his
    PUBLIC faith and roles, his age taken as now. A world forged before the
    beard existed carries none, and `physique` (revision 1) never runs on it
    again — hence its own revision. Idempotent, write-once, other fields and
    women's sheets untouched."""
    from db import physique as physique_mod
    bearded = physique_mod.ensure_facial_hair(conn)
    if bearded:
        print(f"[physique] doctor: stamped facial hair for {bearded} men")


def _mig_outfits(conn):
    """Revision 1's dressing pass. The curated prose wardrobe it once stamped
    is retired (clothes-values epic): portrait.ensure_outfits now dresses any
    soul still lacking outfit VALUES through outfit_store.wear(), so a world
    this old is dressed from values here and by outfit-values (revision 4)."""
    from db import portrait as _portrait_doctor
    dressed = _portrait_doctor.ensure_outfits(conn)
    if dressed:
        print(f"[outfits] doctor: dressed {dressed} nobles/officers/martial "
              f"from the curated wardrobe")


def _mig_outfit_values(conn):
    """A world forged before clothes were values: every living soul's worn
    set rolled, its clothing prose replaced by the sentence derived from it
    (the LLM no longer authors clothing). Old prose on the dead is left."""
    _dress_everyone(conn, "migration")


def _rt_dress_undressed(conn):
    """Anyone minted undressed since the last boot (a mint path that set no
    faith and no dress) is dressed now. One read when there is nothing to do."""
    from db import outfit_store
    if not outfit_store.outfit_ready(conn):
        return
    dressed = outfit_store.dress_all_undressed(conn)
    if dressed:
        print(f"[outfit] runtime: dressed {dressed} souls minted undressed")


def _rt_knights(conn):
    """Ensure `c.home_id` exists on Character and backfill `home_id` on the
    player's fort knights on load (knights epic P1a). Runs `knights.migrate_player`
    so roster count and cached finance military agree at load (B-1)."""
    from db import knights
    knights._ensure_home_col(conn)
    pid = knights.player_id(conn)
    if pid:
        top_tid = knights.top_title_of(conn, pid)
        fort_id = knights.seat_fort_of(conn, top_tid, holder_cid=pid) if top_tid else None
        if fort_id:
            healed = knights.backfill_fort_knight_homes(conn, fort_id)
            if healed:
                try:
                    from db import household_generator as hg
                    hg.ensure_lord_knows_his_circle(conn)
                except Exception as exc:
                    print(f"[doctor] knights circle acquaint skipped: {exc}")
        if top_tid:
            try:
                knights.migrate_player(conn, title_id=top_tid)
            except Exception:
                pass


def _rt_captains(conn):
    """Ensure Captain of the Guard exists at seats and town barrack sergeants
    are doctored to Watch Sergeant (knights epic P4a, L-2, idempotent)."""
    from db import household_generator
    try:
        household_generator.doctor_captains(conn)
    except Exception:
        pass


def _rt_gaol_locks(conn):
    """Every door from a gaol room to another Room carries its iron lock
    (bugs-1129c): arch_hplan laid the gaol an OPEN back door to the West
    Passage, so a soul put in an H-plan gaol simply walked out (shut_in never
    held, the gaoler's round had nobody to let out). The grammar now locks it;
    this heals keeps already built. Idempotent: a locked door is left. Runtime,
    not a migration: a keep materialised later from an old plan is healed too;
    castle-upgrade stays at CASTLE_LOFTS_REVISION (24); _rt_gaol_locks stays RUNTIME."""
    # Both directions of each gaol door, with their locks: the materialiser
    # locks ONE direction (a->b) and leaves the reverse false, so a pair is
    # healed only when NEITHER direction is locked (else every locked gaol
    # gate's reverse edge would be re-stamped on every boot).
    pairs = {}
    for q, fwd in (("(r:LocationNode)-[e:CONNECTS_TO]->(o:LocationNode)", True),
                   ("(r:LocationNode)<-[e:CONNECTS_TO]-(o:LocationNode)", False)):
        res = conn.execute(
            "MATCH (f:LocationNode)-[:CONTAINS]->(s:LocationNode)-[:CONTAINS]->"
            + q + " WHERE r.type = 'Room' AND o.type = 'Room' "
            "AND r.blob CONTAINS 'gaol' "
            "RETURN f.id, r.id, r.blob, o.id, o.blob, e.locked")
        while res.has_next():
            fid, rid, rb, oid, ob, lk = res.get_next()
            try:
                if (json.loads(rb or "{}").get("room_role") != "gaol"
                        or json.loads(ob or "{}").get("room_role") in ("gaol", "cell")):
                    continue
            except Exception:
                continue
            ent = pairs.setdefault(frozenset((rid, oid)),
                                   {"fid": fid, "edge": None, "locked": False})
            ent["locked"] = ent["locked"] or bool(lk)
            if fwd:
                ent["edge"] = (rid, oid)
            elif ent["edge"] is None:
                ent["edge"] = (oid, rid)
    fix = [(e["fid"], e["edge"][0], e["edge"][1]) for e in pairs.values()
           if not e["locked"] and e["edge"]]
    if not fix:
        return
    for _fid, a, b in fix:
        conn.execute("MATCH (a:LocationNode {id: $a})-[e:CONNECTS_TO]->"
                     "(b:LocationNode {id: $b}) SET e.locked = true, e.lock_dc = 15",
                     {"a": a, "b": b})
    try:
        from db import door_locks, keys
        door_locks._LOCK_MEMO.clear()
        door_locks._GEO.clear()
        keys.forget_memos()
    except Exception:
        pass
    from db import castle_keys
    for fid in sorted({f for f, _a, _b in fix}):
        try:
            castle_keys.reconcile(conn, fid)
        except Exception as exc:
            print(f"[doctor] gaol-locks: keys of {fid} skipped: {exc}")
    print(f"[doctor] gaol-locks: {len(fix)} open gaol door(s) given the iron lock")


def _rt_noble_lodging(conn):
    """Run `noble_lodging.rehouse_keep` once per materialised keep (gated by
    the per-keep idempotent flag `noble_lodging_v` in `Structure.blob`)."""
    from db import noble_lodging
    # a keep built before the beds stood in rows along the walls has its
    # common rooms' beds laid again once (castle-beds A/B, 11-05)
    r = noble_lodging.ensure_world_bed_rows(conn)
    if r:
        print(f"[doctor] noble-lodging: beds laid in rows in {r} built keep(s)")
    n = noble_lodging.ensure_world_noble_lodging(conn)
    if n:
        print(f"[doctor] noble-lodging: rehoused {n} materialised keep(s)")


def _rt_great_hall_benches(conn):
    """Re-lay Great Halls whose benches leapfrogged or crowded (idempotent)."""
    from db import castle_plan
    n = castle_plan.heal_great_hall_benches(conn)
    if n:
        print(f"[doctor] great-hall-benches: re-laid {n} Great Hall(s)")


def _mig_castles(conn):
    """Keeps built before the current CastlePlan version, rebuilt roster-sized.
    Ghost duplicates folded into the real keep first, stale county rows swept."""
    from db.castle_grounds import (dedupe_fort_keeps, repair_stale_counties,
                                   upgrade_legacy_castles)
    dedupe_fort_keeps(conn)
    repair_stale_counties(conn)
    upgrade_legacy_castles(conn)


def _mig_trait_floor(conn):
    """NO HALF-BAKED SOULS: heal every already-enriched soul whose trait sheet
    is thin — junk census pre-rolls an older enrichment kept verbatim.
    Idempotent; a healthy sheet is never touched and prose never is."""
    from db.generator import top_up_thin_traits
    res = conn.execute(
        "MATCH (c:Character) WHERE coalesce(c.is_placeholder, false) = false "
        "AND coalesce(c.is_dead, false) = false "
        "AND NOT 'Player' IN c.roles "
        "RETURN c.id, c.visible_traits")
    healed = 0
    while res.has_next():
        cid, vis = res.get_next()
        if len([t for t in (vis or []) if str(t).strip()]) < 2:
            if top_up_thin_traits(conn, cid):
                healed += 1
    if healed:
        print(f"[realm] trait floor healed {healed} half-baked souls")


def _mig_attendant_age(conn):
    """Body service is near-grown work: no page or handmaid under ELEVEN."""
    from db.household_generator import ensure_attendant_age_floor
    ensure_attendant_age_floor(conn)


def _mig_weddings(conn):
    """Every marriage carries the day it was made.

    THE GRAPH HELD NO WEDDING AT ALL: the timeline reckoned one on every read
    inside player_api, where no other lane could see it. The day is now dealt
    once (db/life_facts.wedding_day) and stamped onto both directed rows.

    Runs in the MIGRATION band on purpose, which at boot is AFTER the realm
    band — `ensure_noble_matches` mints marriages in there, and a pass that
    ran first would leave those without a day. Idempotent: a row that already
    carries one is never re-reckoned, so a healed world costs one scan. A
    marriage made in PLAY, after this world is stamped, is covered by
    `life_facts.wed_day_of`, which falls back to the same single rule.
    """
    from db import life_facts
    life_facts.ensure_wed_column(conn)
    stamped = life_facts.stamp_weddings(conn, life_facts.game_date_of(conn))
    if stamped:
        print(f"[weddings] doctor: dealt a wedding day to {stamped} marriages")


def _mig_lover_acquaintance(conn):
    """Ensure every lover of the player holds mutual HAS_MET and KNOWS_NAME.

    Found 2026-10-10: a world-gen lover at his own seat (an under-cook) held
    IS_LOVER but no HAS_MET either way and no KNOWS_NAME from him, already in
    the first save after the forge. The forge marked player_bonds met but
    minted no name for them; repair_met_flood's keep list lacked IS_LOVER.
    """
    from db.acquaintance import ensure_has_met
    from db.name_knowledge import ensure_knows_name
    prow = conn.execute("MATCH (p:Character) WHERE 'Player' IN p.roles RETURN p.id")
    if not prow.has_next():
        return
    pid = prow.get_next()[0]
    lovers = conn.execute(
        "MATCH (p:Character {id: $pid})-[:IS_LOVER]-(l:Character) "
        "WHERE coalesce(l.is_dead, false) = false RETURN l.id ORDER BY l.id",
        {"pid": pid})
    healed = 0
    while lovers.has_next():
        lid = lovers.get_next()[0]
        ensure_has_met(conn, pid, lid)
        ensure_knows_name(conn, pid, lid, "lover", 0)
        ensure_knows_name(conn, lid, pid, "lover", 0)
        healed += 1
    if healed:
        print(f"[lovers] doctor: ensured mutual acquaintance and name knowledge for {healed} player lover(s)")


# ---------------------------------------------------------------------------
# RUNTIME — every boot, ungated. Each must be cheap when there is nothing to
# mend: one read, and a write only when something is found.
# ---------------------------------------------------------------------------

def _rt_arms(conn):
    """Heraldry P1b: every house and title without arms is given them, through
    the one minting door (db/heraldry_store.py). Outside any transaction; a
    few reads when nothing is missing. RUNTIME, not a migration: a fresh world
    is armed on its first boot, an old one on its next, the same way."""
    from db import heraldry_store
    from db.schema import ensure_migrations
    ensure_migrations(conn)
    got = heraldry_store.ensure_world_arms(conn)
    if got["houses"] or got["titles"]:
        print(f"[doctor] arms: {got}")


def _rt_heralds(conn):
    """Deed reactions P5: every ruler's court is given a herald (the household
    office, db/herald.py) where a suitable adult lives. RUNTIME, not a
    migration: no revision bump - a fresh world is seated on its first boot, an
    old one on its next, and a court that has one costs two reads."""
    from db import herald
    n = herald.ensure_heralds(conn)
    if n:
        print(f"[doctor] heralds seated: {n}")


def _rt_foreman(conn):
    """P6 (R8/D12): the player's seat keeps ONE Master of Works (db/foreman.py). RUNTIME and
    idempotent: seated once per seat fort, never re-minted after a dismissal or a death."""
    from db import foreman
    foreman.ensure_player_foreman(conn)


def _rt_weather_seed(conn):
    """A new world or pre-weather save has no weather_state until the first
    midnight tick: seed it now so day 1 has fronts and snow. One auto-committed
    write, outside any transaction (weather.daily_pass)."""
    from db import weather
    if not weather.has_state(conn):
        weather.daily_pass(conn, 0, [])


def _rt_journey_ghosts(conn):
    """Drop the player's stranded LEGACY road row.

    /api/player/travel used to register an old-style solo trip — a
    GameState.journeys row with no `v` — and leave it for ticks to carry. Only
    /api/tick's journey pass ever advanced one; normal play spends time through
    world_clock.advance, which never touches journeys. So a trip the player
    never waited out sat at "0 of 841 minutes" for good: the world map drew his
    party parked on his own seat, and main.seat_lord_indoors yielded to it and
    left him standing outdoors at every boot. The county map's descend made
    one silently (POST /api/player/travel, then the settlement's spyglass view).

    That endpoint now only walks (a short trip lands in the request; a longer
    one is a 409 and the map table's) and writes no row at all, so a player
    row without `v == 2` can only be a leftover, and nothing will move it again.
    DROPPED, not completed: his body never left — he stands where he set out
    from, and that is where the world has been playing him.

    Left exactly as they are: every NPC row, the demo courier (a legacy row
    too, but nobody's player), and every party journey (`v == 2`), the lord's
    own included.
    """
    import json
    try:
        res = conn.execute("MATCH (g:GameState) RETURN g.journeys")
        raw = res.get_next()[0] if res.has_next() else ""
    except Exception:
        return                  # no journeys column yet: no rows to strand
    if not raw:
        return
    try:
        journeys = json.loads(raw)
    except (TypeError, ValueError):
        return
    if not isinstance(journeys, list):
        return
    keep, dropped = [], []
    for j in journeys:
        if isinstance(j, dict) and j.get("is_player") and j.get("v") != 2:
            dropped.append(j)
        else:
            keep.append(j)
    if not dropped:
        return
    conn.execute("MATCH (g:GameState) SET g.journeys = $j",
                 {"j": json.dumps(keep)})
    said = "; ".join(
        f"{j.get('from')} -> {j.get('to')} "
        f"({j.get('minutes_done', 0)}/{j.get('minutes_total', 0)}m)"
        for j in dropped)
    print(f"[doctor] journey-ghost: dropped {len(dropped)} stranded legacy "
          f"player road row(s) nothing could advance — {said}; the lord stays "
          f"where he stands")


def _mig_secrets_to_deeds(conn):
    """Crimes & Punishment C1: a soul's secrets move from the JSON list in
    `Character.secret` into the Deed store, the ONE store (the user,
    2026-10-10: not two systems for one thing). Each entry becomes a deed
    (an affair is ONE deed for both lovers), the soul's own sentence rides its
    INVOLVED_IN edge in the old list order, `known_to` becomes KNOWS_DEED, and
    the column is emptied — nothing reads or writes it after this.

    Idempotent: deed ids are deterministic and a soul whose column is already
    empty is skipped. The Deed schema is created first, OUTSIDE any
    transaction (Kuzu law 4)."""
    from db import deeds, secret_store
    deeds.configure(conn)
    res = conn.execute("MATCH (c:Character) WHERE c.secret IS NOT NULL "
                       "AND c.secret <> '' RETURN c.id, c.secret ORDER BY c.id")
    rows = []
    while res.has_next():
        rows.append(res.get_next())
    moved = 0
    for cid, raw in rows:
        try:
            entries = secret_store.load(raw)
            deeds.write_entries(conn, cid, entries)
            conn.execute("MATCH (c:Character {id: $c}) SET c.secret = ''",
                         {"c": cid})
            moved += 1
        except Exception as exc:
            print(f"[doctor] secrets-to-deeds {cid} skipped: {exc}")
    print(f"[doctor] secrets-to-deeds: {moved} soul(s) moved to the Deed store")


def _mig_people_and_caps(conn):
    """Military options G2: existing worlds get their people counted in
    GameState.manpower_state, and the war engine's replenishment strength caps
    (war_state['mil_cap']) are re-snapshotted from county people and realm
    household strengths.

    Idempotent: recomputes and overwrites; running it twice gives the same
    result."""
    from db import war_engine

    # ONE door: war_engine.refresh_caps counts the people (manpower.ensure_all),
    # derives every title's cap from them and re-reads every strength facade.
    ws = war_engine._load_state(conn)
    caps = war_engine.refresh_caps(conn, ws)
    war_engine._save_state(conn, ws)
    print(f"[doctor] people_and_caps: {len(caps)} military caps re-read "
          f"from the people")


def _mig_temperament(conn):
    """Realm Statecraft 1.1: ruling-house placeholders (title holders and
    heirs) with a thin sheet are dealt a temperament, deterministically from
    their id; ruler<->ruler first glance is then redone, because it rolled
    trait-blind. Idempotent: a dealt soul has >= 2 traits and is skipped."""
    from db import temperament
    rolled, redone = temperament.backfill(conn)
    print(f"[doctor] temperament: {rolled} soul(s) dealt a temperament, "
          f"{redone} ruler pair(s) first-glanced again")


def _mig_ruler_matches(conn):
    """Run the match pass once over every ruling head of an existing world.

    The same `ensure_noble_matches` the forge runs - idempotent (anyone wed or
    promised is skipped, so it never unmarries anyone) - minus the player's and
    the liege's houses: those were matched at the forge, and a world in play
    does not marry off the lord's family under him. The wizard's "kin married
    at the start" switch is honoured inside it."""
    from db.generate_rulers import ensure_noble_matches
    tally = ensure_noble_matches(conn, skip_first_heads=True)
    print(f"[doctor] ruler matches: {tally.get('wed', 0)} wed, "
          f"{tally.get('promised', 0)} promised, "
          f"{tally.get('alliances', 0)} alliance(s)")


def _mig_household_roles(conn):
    """Household roles (spec v1, 2026-10-14): assign mistresses to existing
    ladies-in-waiting and roles to existing commoner officer kin across all
    keeps. Idempotent; never creates or deletes a Character, never removes an
    existing handmaid, and never mints HAS_MET."""
    from db import household_roles
    household_roles.doctor_all(conn)


GLAD_BACKFILL_MAX = 2000          # deeds one run will touch (newest first)
GLAD_BACKFILL_DAYS = 365          # a settled deed older than this gains nothing
_OPEN_CASE_STATES = ["grievance", "accused", "bound_over", "tried"]


def _chunks(items, n=500):
    items = list(items)
    for i in range(0, len(items), n):
        yield items[i:i + n]


def _mig_glad_deeds(conn):
    """Matters epic B4: apply deeds.GLAD_RULES to EXISTING deeds that have no
    beneficiary - only those in an open case or less than a year old (an old
    settled murder gains nothing from a new glad edge, and a decade-old world
    holds tens of thousands of deeds), newest first, at most
    GLAD_BACKFILL_MAX. Everything is PRELOADED in a fixed handful of bulk
    queries (deeds, beneficiary edges, involved souls, the victims' rivals and
    their opinions, the doers' spouses, the dead victims' children); the rules
    are then computed in Python, mirroring deeds.glad_for exactly (same rival
    cap, same threshold, same exclusions). A past murder's heir is not
    recoverable after succession: the eldest LIVING child stands in (the order
    death_engine.kill uses). Idempotent: a deed that has a beneficiary is
    skipped, so a second run adds nothing. Runs outside any transaction; a
    deed that fails prints and the rest go on."""
    from db import deeds
    from db.death_engine import order_heirs
    deeds.configure(conn)
    rows_ = deeds._rows
    now = deeds._now(conn)
    horizon = now - GLAD_BACKFILL_DAYS * 1440
    open_ids = {r[0] for r in rows_(
        conn, "MATCH (k:CaseNode) WHERE k.state IN $s AND coalesce(k.deed_id, '') <> '' "
              "RETURN DISTINCT k.deed_id", {"s": _OPEN_CASE_STATES})}
    cand = []
    for did, kind, victim, minute in rows_(
            conn, "MATCH (d:Deed) WHERE d.kind IN $k "
                  "RETURN d.id, d.kind, d.victim_id, d.minute "
                  "ORDER BY d.minute DESC, d.id", {"k": sorted(deeds.GLAD_RULES)}):
        if did in open_ids or int(minute or 0) >= horizon:
            cand.append((did, kind, victim or ""))
    have = set()
    for part in _chunks(c[0] for c in cand):
        have.update(r[0] for r in rows_(
            conn, "MATCH (c:Character)-[r:INVOLVED_IN]->(d:Deed) "
                  "WHERE d.id IN $d AND r.role IN ['beneficiary', 'heir'] "
                  "RETURN DISTINCT d.id", {"d": part}))
    cand = [c for c in cand if c[0] not in have][:GLAD_BACKFILL_MAX]
    if not cand:
        print("[doctor] glad-deeds: 0 deeds, 0 beneficiaries "
              "(heirs approximated by eldest child)")
        return
    inv = {}
    for part in _chunks(c[0] for c in cand):
        inv.update(deeds.involved_bulk(conn, part))
    victims = sorted({c[2] for c in cand if c[2]})
    actors = sorted({cid for c in cand for cid, role in inv.get(c[0], [])
                     if role == "actor" and cid})
    rivals, opinion, kids, spouses = {}, {}, {}, {}
    for part in _chunks(victims):
        for v, r in rows_(
                conn, "MATCH (r:Character)-[:IS_RIVAL]-(v:Character) "
                      "WHERE v.id IN $v AND NOT coalesce(r.is_dead, false) "
                      "RETURN DISTINCT v.id, r.id ORDER BY v.id, r.id",
                {"v": part}):
            rivals.setdefault(v, []).append(r)
        for p, k, dob, gender, dead, player, status in rows_(
                conn, "MATCH (p:Character)-[:IS_PARENT_OF]->(k:Character) "
                      "WHERE p.id IN $v AND coalesce(p.is_dead, false) = true "
                      "RETURN DISTINCT p.id, k.id, k.dob, k.gender, "
                      "coalesce(k.is_dead, false), 'Player' IN k.roles, "
                      "coalesce(k.birth_status, 'legitimate')", {"v": part}):
            kids.setdefault(p, []).append(
                {"cid": k, "dob": dob, "gender": gender or "",
                 "dead": bool(dead), "player": bool(player),
                 "birth_status": status or "legitimate"})
    all_rivals = sorted({r for rs in rivals.values() for r in rs})
    for part in _chunks(all_rivals):
        for a, b, s in rows_(
                conn, "MATCH (a:Character)-[o:OPINION_OF]->(b:Character) "
                      "WHERE a.id IN $a AND b.id IN $b "
                      "RETURN a.id, b.id, o.score",
                {"a": part, "b": victims}):
            opinion[(a, b)] = int(s or 0)
    for part in _chunks(actors):
        for a, s in rows_(
                conn, "MATCH (a:Character)-[:MARRIED_TO]-(s:Character) "
                      "WHERE a.id IN $a AND NOT coalesce(s.is_dead, false) "
                      "RETURN DISTINCT a.id, s.id ORDER BY a.id, s.id",
                {"a": part}):
            spouses.setdefault(a, []).append(s)

    n_deeds = n_ben = 0
    for did, kind, victim in cand:
        try:
            roles = inv.get(did, [])
            actor = next((c for c, r in roles if r == "actor"), "")
            partners = [c for c, r in roles if r == "partner"]
            skip = {actor or "", victim or "", *partners}
            rule = deeds.GLAD_RULES.get(kind, ())
            out = []
            heir = ""
            if "heir" in rule and victim:
                living = [k for k in order_heirs(kids.get(victim, []), "")
                          if not k["dead"]]
                heir = living[0]["cid"] if living else ""
                if heir in skip:
                    heir = ""
            if "victim_rivals" in rule and victim:
                for rid in rivals.get(victim, []):
                    if len([c for c in out if c != heir]) >= deeds.GLAD_RIVAL_CAP:
                        break
                    if rid in skip or rid in out:
                        continue
                    if opinion.get((rid, victim), 0) <= deeds.GLAD_RIVAL_OPINION:
                        out.append(rid)
            if "doer_spouse" in rule and actor:
                for sid in spouses.get(actor, []):
                    if sid not in skip and sid not in out:
                        out.append(sid)
            for cid in out:
                deeds.add_beneficiary(conn, did, cid)
            # The heir: a MOTIVE, his own role - never glad (deeds.record).
            if heir:
                deeds._involve(conn, heir, did, "heir")
            if out or heir:
                n_deeds += 1
                n_ben += len(out)
        except Exception as exc:
            print(f"[doctor] glad-deeds {did} skipped: {exc}")
    print(f"[doctor] glad-deeds: {n_deeds} deeds, {n_ben} beneficiaries "
          f"(heirs approximated by eldest child)")


def _mig_annals(conn):
    """Revision 12: the Annals' skeleton on a world forged before them. The
    Deed table (+ end_minute/part_of) and Character.annals_v are DDL, made
    first, outside any transaction (law 4); build_skeleton writes in
    auto-commit chunks and is idempotent."""
    from db import deeds, annals
    from db.schema import ensure_migrations
    deeds.ensure_schema(conn)
    ensure_migrations(conn)
    res = annals.build_skeleton(conn, annals.world_start())
    print(f"[doctor] annals: skeleton {res}")


def _mig_houses(conn):
    """Heraldry P1a: stamp Character.dynasty on every noble who has none, from
    his name (db/houses.py). Idempotent, no transaction, commoners untouched."""
    from db import houses
    print(f"[doctor] houses: {houses.backfill(conn)} noble(s) given their house")


def _mig_secret_knowers(conn):
    """Revision 14: roll who already knows each soul's world-gen secrets
    (annals.roll_all_secret_knowers - the ONE roll). Only MISSING KNOWS_DEED
    edges are added: idempotent, removes and alters nothing, no regard moves
    (annals Law R2)."""
    from db import annals
    print(f"[doctor] secret-knowers: {annals.roll_all_secret_knowers(conn)} "
          f"knower(s) added")


def _mig_lover_origins(conn):
    """Revision 19: (a) the lord's lovers leave their traits (the forge's loop
    in population_engine.insert_into_db: deeds.intimacy_traits for every
    IS_LOVER of the player - idempotent, _add_hidden skips a held trait), and
    (b) every standing lover pair lacking one gets its secret `lovers_begun`
    (annals.backfill_lovers_begun - skips a pair that holds one)."""
    from db import annals, deeds
    deeds.ensure_schema(conn)
    rows = conn.execute("MATCH (p:Character)-[:IS_LOVER]-(c:Character) "
                        "WHERE 'Player' IN p.roles RETURN DISTINCT p.id, c.id "
                        "ORDER BY p.id, c.id")
    pairs = []
    while rows.has_next():
        pairs.append(tuple(rows.get_next()))
    for pid, cid in pairs:
        deeds.intimacy_traits(conn, pid, cid)
    made = annals.backfill_lovers_begun(conn)
    print(f"[doctor] lover-origins: {len(pairs)} lover(s) of the lord marked, "
          f"{made} lovers_begun deed(s) written")


def _mig_inn_chamber_locks(conn):
    """Revision 21: every inn guest chamber's door carries an iron lock
    (keys.ensure_inn_chamber_locks; idempotent)."""
    from db import keys
    n = keys.ensure_inn_chamber_locks(conn)
    if n:
        print(f"[doctor] inn-chamber-locks: {n} guest chamber door(s) given a lock")


def _mig_castle_keys(conn):
    """Revision 22: the keep's keys become items (castle_keys.reconcile_all) and
    the flavour 'Ring of Household Keys' is retired (DETACH DELETE: the lord's
    office keys are his ring). Idempotent."""
    from db import castle_keys
    n = 0
    res = conn.execute("MATCH (i:ItemNode) WHERE i.name = 'Ring of Household Keys' "
                       "AND coalesce(i.bonus, '') <> 'key' RETURN i.id")
    ids = []
    while res.has_next():
        ids.append(res.get_next()[0])
    for iid in ids:
        conn.execute("MATCH (i:ItemNode {id: $i}) DETACH DELETE i", {"i": iid})
        n += 1
    done = castle_keys.reconcile_all(conn)
    minted = sum(r.get("minted", 0) for r in done.values())
    print(f"[doctor] castle-keys: {len(done)} keep(s) reconciled, {minted} key(s) "
          f"handed out, {n} household ring item(s) retired")


def heal_non_christian_holy_fittings(conn):
    """Heal existing non-Christian grammar-castle chapels and lazily-raised
    settlement/POI holy buildings (plus diaspora Synagogues in Christian counties).

    For non-Christian castle chapels:
      - renames room 'Chapel' -> faith's `castle_chapel` (e.g. 'Moon Chapel'),
        and 'Chapel Gallery' -> '<castle_chapel> Gallery';
      - replaces Christian altars ('High Altar' / 'Altar') with the faith group's
        fitting ('Altar Stone' for pagan, 'Prayer Niche' for abrahamic, 'Table' for none);
      - renames 'Pews Row' -> 'Bench' for abrahamic, and removes 'Pews Row' for
        pagan/none (matching castle_plan._furnish_fixed);
      - removes 'Sanctuary Lamp' for pagan/none when another light exists in the room
        (else renames it 'Candle Stand'), keeping it for abrahamic (castle_plan._furnish_lights).
    Christian castles and Christian town churches are left 100% untouched. Idempotent."""
    from db import light_state, religion, religion_catalog
    from db.population_engine import _holy_altar_for_group, holy_fittings_rename

    stmt_rename = conn.prepare("MATCH (l:LocationNode {id: $id}) SET l.name = $name")

    rooms_renamed = 0
    assets_renamed = 0
    assets_deleted = 0

    # 1. Existing castle sacred rooms (Fortification -> Structure -> Room: chapel,
    #    chapel_second, and oratory/vestry which also carry a Sanctuary Lamp)
    res = conn.execute(
        "MATCH (f:LocationNode)-[:CONTAINS]->(b:LocationNode)-[:CONTAINS]->(rm:LocationNode) "
        "WHERE f.type = 'Fortification' AND b.type = 'Structure' AND rm.type = 'Room' "
        "RETURN f.id, rm.id, rm.name, rm.blob ORDER BY f.id, rm.id")
    chapels = []
    while res.has_next():
        fid, rid, rname, rblob = res.get_next()
        try:
            blob = json.loads(rblob) if isinstance(rblob, str) and rblob else (rblob or {})
        except (TypeError, ValueError):
            blob = {}
        if not isinstance(blob, dict):
            blob = {}
        role = blob.get("room_role") or ""
        pkey = blob.get("plan_key") or ""
        if role in ("chapel", "chapel_second", "oratory") or pkey in ("chapel", "chapel_0", "chapel_1"):
            chapels.append((fid, rid, rname or "", role))

    fort_faith_cache = {}
    for fid, rid, rname, _role in chapels:
        if fid not in fort_faith_cache:
            try:
                fort_faith_cache[fid] = religion.fort_faith(conn, fid)
            except Exception:
                fort_faith_cache[fid] = "rel_catholic"
        faith_id = fort_faith_cache[fid]
        cat_entry = religion_catalog.get(faith_id)
        grp = cat_entry.get("group", "christian")
        if grp == "christian":
            continue

        raw_chapel = cat_entry.get("castle_chapel")
        if raw_chapel:
            if rname == "Chapel" and raw_chapel != rname:
                conn.execute(stmt_rename, {"id": rid, "name": raw_chapel})
                rooms_renamed += 1
            elif rname == "Chapel Gallery":
                conn.execute(stmt_rename, {"id": rid, "name": f"{raw_chapel} Gallery"})
                rooms_renamed += 1

        ares = conn.execute(
            "MATCH (rm:LocationNode {id: $rid})-[:CONTAINS]->(a:LocationNode) "
            "WHERE a.type = 'AssetPoint' RETURN a.id, a.name ORDER BY a.id",
            {"rid": rid})
        assets = []
        while ares.has_next():
            assets.append(ares.get_next())
        if not assets:
            continue

        has_other_light = any(
            (nm or "") != "Sanctuary Lamp"
            and (light_state.is_lightable(nm) or light_state.is_kept_fire(nm))
            for _, nm in assets
        )
        altar_target = _holy_altar_for_group(grp)
        for aid, aname in assets:
            nm = aname or ""
            if "Altar" in nm:
                if altar_target and nm != altar_target:
                    conn.execute(stmt_rename, {"id": aid, "name": altar_target})
                    assets_renamed += 1
            elif "Pews" in nm:
                if grp == "abrahamic":
                    conn.execute(stmt_rename, {"id": aid, "name": "Bench"})
                    assets_renamed += 1
                else:
                    conn.execute("MATCH (a:LocationNode {id: $id}) DETACH DELETE a", {"id": aid})
                    assets_deleted += 1
            elif nm == "Sanctuary Lamp" and grp not in ("christian", "abrahamic"):
                if has_other_light:
                    conn.execute("MATCH (a:LocationNode {id: $id}) DETACH DELETE a", {"id": aid})
                    assets_deleted += 1
                else:
                    conn.execute(stmt_rename, {"id": aid, "name": "Candle Stand"})
                    assets_renamed += 1
                    has_other_light = True

    # 2. Existing town / village / POI holy buildings (including diaspora Synagogues)
    cres = conn.execute(
        "MATCH (c:LocationNode) WHERE c.type = 'County' RETURN c.id ORDER BY c.id")
    counties = []
    while cres.has_next():
        counties.append(cres.get_next()[0])
    town_renamed = 0
    for cid in counties:
        try:
            rel_id = religion.county_faith(conn, cid)
            town_renamed += holy_fittings_rename(
                conn, cid, rel_id, stmt_rename, skip_forts=True)
        except Exception as exc:
            print(f"[doctor] holy-fittings county {cid} skipped: {exc}")

    total = rooms_renamed + assets_renamed + assets_deleted + town_renamed
    if total:
        try:
            light_state.clear_caches()
        except Exception:
            pass
        print(f"[doctor] holy-fittings: {rooms_renamed} chapel room(s) renamed, "
              f"{assets_renamed} castle fitting(s) renamed, {assets_deleted} removed, "
              f"{town_renamed} settlement fitting(s) renamed")
    return {
        "rooms_renamed": rooms_renamed,
        "assets_renamed": assets_renamed,
        "assets_deleted": assets_deleted,
        "town_renamed": town_renamed,
    }


def _mig_holy_fittings(conn):
    """Revision 23: heal non-Christian castle chapels and lazy-raised town holy fittings."""
    heal_non_christian_holy_fittings(conn)


def _mig_shop_doors(conn):
    """Revision 25 (124609): upgrade already-raised craft shops lacking `shop_plan`
    onto town_shop_plan, and remove any Window overlapping a doorway (<= 1.0 m)."""
    import math
    from db import (
        castle_grounds,
        generate_on_demand as gd,
        light_state,
        poi_generator as pg,
        presence_seed,
        sleep_assign,
        town_shop_plan as tsp,
    )

    pid = None
    try:
        pr = conn.execute(
            "MATCH (c:Character) WHERE 'Player' IN c.roles RETURN c.id ORDER BY c.id LIMIT 1"
        )
        if pr.has_next():
            pid = pr.get_next()[0]
    except Exception:
        pid = None

    sres = conn.execute(
        "MATCH (p:LocationNode)-[:CONTAINS]->(b:LocationNode) "
        "WHERE b.type = 'Structure' "
        "RETURN p.id, b.id, b.name, b.blob, b.local_x, b.local_y, b.width, b.height, b.elevation "
        "ORDER BY b.id"
    )
    structs = []
    while sres.has_next():
        structs.append(sres.get_next())

    upgraded = 0
    for parent_id, bid, bname, bblob_str, lx, ly, w, l, elev in structs:
        try:
            blob = json.loads(bblob_str) if isinstance(bblob_str, str) and bblob_str else {}
        except (TypeError, ValueError):
            blob = {}
        if not isinstance(blob, dict):
            blob = {}
        subcat = blob.get("charter_subcategory") or blob.get("kind") or ""
        if subcat not in tsp.SHOP_KINDS:
            continue

        rres = conn.execute(
            "MATCH (b:LocationNode {id: $id})-[:CONTAINS]->(r:LocationNode) "
            "WHERE r.type = 'Room' RETURN r.id, r.blob ORDER BY r.id",
            {"id": bid},
        )
        rooms = []
        while rres.has_next():
            rooms.append(rres.get_next())
        if not rooms:
            continue
        has_shop_plan = False
        for _rid, rb_str in rooms:
            try:
                rb = json.loads(rb_str) if isinstance(rb_str, str) and rb_str else {}
            except (TypeError, ValueError):
                rb = {}
            if isinstance(rb, dict) and rb.get("shop_plan"):
                has_shop_plan = True
                break
        if has_shop_plan:
            continue

        lx_val = float(blob["local_x"]) if isinstance(blob.get("local_x"), (int, float)) else float(lx or 50.0)
        ly_val = float(blob["local_y"]) if isinstance(blob.get("local_y"), (int, float)) else float(ly or 50.0)
        w_raw = round(float(w), 5) if w else 8.0
        l_raw = round(float(l), 5) if l else 9.0
        sw = max(tsp.MIN_LOT[0], w_raw)
        sl = max(tsp.MIN_LOT[1], l_raw)
        angle = float(blob.get("angle", 0.0))
        selev = float(elev or 0.0)
        hall_wealth = gd._hall_wealth(conn, parent_id, (subcat,))
        shop_lot = blob.get("shop_lot") if isinstance(blob.get("shop_lot"), dict) else None
        faith = blob.get("faith")

        castle_grounds._clear_muster_at(conn, bid, bname or subcat)
        castle_grounds._reparent_room_items(conn, bid)
        stepped_out = castle_grounds._raze_interior(conn, bid)

        new_nodes, new_edges = [], []
        pg.generate_house_interior(
            new_nodes, new_edges, bid, subcat,
            lx_val, ly_val, sw, sl, angle, selev, parent_id,
            venue_kind=blob.get("venue_kind"), hall_wealth=hall_wealth,
            shop_lot=shop_lot, faith=faith,
        )
        conn.execute("BEGIN TRANSACTION")
        try:
            gd._insert_nodes_edges(conn, new_nodes, new_edges)
            conn.execute("COMMIT")
        except Exception:
            try:
                conn.execute("ROLLBACK")
            except Exception:
                pass
            raise

        try:
            sleep_assign.ensure_sleep_assignments(conn, bid)
        except Exception as exc:
            print(f"[doctor] shop-doors sleep assign skipped for {bid}: {exc}")

        new_room_ids = {n["id"] for n in new_nodes if n.get("type") == "Room"}
        ent_rid = next(
            (n["id"] for n in new_nodes
             if n.get("type") == "Room" and (n.get("blob") or {}).get("plan_key") == "shop"),
            next((n["id"] for n in new_nodes if n.get("type") == "Room" and n.get("z_level", 0) == 0), None),
        )
        if stepped_out and ent_rid:
            locs = {}
            try:
                presence_seed.seed_structure_presence(conn, bid, locs, player_id=pid, full=True)
            except Exception:
                locs = {}
            for cid in stepped_out:
                target_rid = locs.get(cid) if locs.get(cid) in new_room_ids else ent_rid
                conn.execute(
                    "MATCH (c:Character {id: $cid})-[loc:LOCATED_IN]->(b:LocationNode {id: $bid}) DELETE loc",
                    {"cid": cid, "bid": bid},
                )
                conn.execute(
                    "MATCH (c:Character {id: $cid}), (r:LocationNode {id: $rid}) "
                    "CREATE (c)-[:LOCATED_IN]->(r)",
                    {"cid": cid, "rid": target_rid},
                )
        upgraded += 1

    door_pts = {}
    for q in (
        "MATCH (b:LocationNode)-[:CONTAINS]->(r:LocationNode)-[e:CONNECTS_TO]->(o:LocationNode) "
        "WHERE b.type = 'Structure' AND r.type = 'Room' AND e.path IS NOT NULL AND e.path <> '' "
        "RETURN b.id, r.z_level, e.path",
        "MATCH (b:LocationNode)-[:CONTAINS]->(r:LocationNode)<-[e:CONNECTS_TO]-(o:LocationNode) "
        "WHERE b.type = 'Structure' AND r.type = 'Room' AND e.path IS NOT NULL AND e.path <> '' "
        "RETURN b.id, r.z_level, e.path",
    ):
        dres = conn.execute(q)
        while dres.has_next():
            bid, rz, path_s = dres.get_next()
            try:
                pts = json.loads(path_s) if isinstance(path_s, str) else path_s
            except Exception:
                continue
            if not isinstance(pts, list):
                continue
            bucket = door_pts.setdefault((bid, int(rz or 0)), [])
            for pt in pts:
                if isinstance(pt, (list, tuple)) and len(pt) >= 2:
                    try:
                        bucket.append((float(pt[0]), float(pt[1])))
                    except (TypeError, ValueError):
                        pass

    wres = conn.execute(
        "MATCH (b:LocationNode)-[:CONTAINS]->(w:LocationNode) "
        "WHERE b.type = 'Structure' AND w.type = 'Window' "
        "RETURN b.id, w.id, w.local_x, w.local_y, w.z_level ORDER BY w.id"
    )
    bad_wins = []
    while wres.has_next():
        bid, wid, wx, wy, wz = wres.get_next()
        if wx is None or wy is None:
            continue
        pts = door_pts.get((bid, int(wz or 0)))
        if not pts:
            continue
        fx, fy = float(wx), float(wy)
        if any(math.hypot(fx - dx, fy - dy) <= 1.0 for dx, dy in pts):
            bad_wins.append(wid)
    for i in range(0, len(bad_wins), 200):
        conn.execute("MATCH (w:LocationNode) WHERE w.id IN $ids DETACH DELETE w",
                     {"ids": bad_wins[i:i + 200]})

    if upgraded or bad_wins:
        try:
            light_state.clear_caches()
        except Exception:
            pass
        print(f"[doctor] shop-doors: {upgraded} legacy shop(s) upgraded, "
              f"{len(bad_wins)} overlapping window(s) removed")


def _mig_crypts_sextons(conn):
    """Revision 26 (OI-2136): additive-only z=-1 keep crypts and church/chapel sextons."""
    from db import graves, poi_generator as pg
    c_made = s_made = 0
    fids = [r[0] for r in graves._rows(
        conn, "MATCH (f:LocationNode)-[:CONTAINS]->(s:LocationNode)-[:CONTAINS]->(r:LocationNode) "
              "WHERE f.type = 'Fortification' AND s.type = 'Structure' AND r.type = 'Room' RETURN DISTINCT f.id ORDER BY f.id")]
    for fid in fids:
        got = pg.post_emit_graves(conn, fid)
        c_made += int(bool(got.get("created_crypt"))); s_made += int(bool(got.get("created_sexton")))
    srows = graves._rows(
        conn, "MATCH (p:LocationNode)-[:CONTAINS]->(s:LocationNode)-[:CONTAINS]->(r:LocationNode) "
              "WHERE p.type IN ['Settlement', 'Village'] AND s.type = 'Structure' AND r.type = 'Room' "
              "RETURN DISTINCT s.id, coalesce(s.name, ''), coalesce(s.blob, '') ORDER BY s.id")
    for sid, sn, bs in srows:
        if graves._is_church(sn, graves._blob(bs)):
            s_made += int(bool(pg.post_emit_graves(conn, sid).get("created_sexton")))
    if c_made or s_made:
        print(f"[doctor] crypts-sextons: {c_made} crypt(s), {s_made} sexton(s) added")


def _mig_exposed_secrets(conn):
    """Revision 20: the secrets the opening hook exposed to the lord
    (KNOWS_FACT key 'secret' via 'opening') get their KNOWS_DEED, so the
    memory card lists them. deeds.learn is check-then-create (a held deed
    returns False), feel=False / queue=False so nothing swings or queues."""
    from db import deeds
    deeds.ensure_schema(conn)
    rows = conn.execute("MATCH (p:Character)-[r:KNOWS_FACT]->(c:Character) "
                        "WHERE 'Player' IN p.roles AND r.key = 'secret' "
                        "AND r.via = 'opening' RETURN DISTINCT p.id, c.id, "
                        "coalesce(r.claim, '') ORDER BY p.id, c.id")
    pairs = []
    while rows.has_next():
        pairs.append(tuple(rows.get_next()))
    learned = 0
    for pid, cid, claim in pairs:
        # the hook's own line rides the fact edge (claim): it names WHICH of
        # the soul's secrets was exposed, not merely the oldest (Argon 11-03)
        did = deeds.secret_deed_for(conn, cid, claim)
        if did and deeds.learn(conn, pid, did, "told", feel=False, queue=False,
                               sctx={"backfill": True}):
            learned += 1
    print(f"[doctor] exposed-secrets: {len(pairs)} exposed secret(s), "
          f"{learned} deed(s) learned by the lord")


def _mig_econ_seed(conn):
    """Revision 16 (Commodities P0): seed GameState.econ_state once for every
    county (industries, date-scaled stores, fort barns, folded market_stock
    and shelf bulk units). Idempotent."""
    from db import econ
    econ.ensure_schema(conn)
    st = econ.load(conn)
    today_ord, d = econ.world_date(conn)
    seeded = econ.ensure_seeded(conn, st, today_ord, d)
    if seeded:
        econ.save(conn, st)
    print(f"[doctor] econ-seed: {len(st.get('counties', {}))} counties "
          f"({'seeded' if seeded else 'already seeded'})")


# The score-only regard tables (schema.py: `score INT64` and nothing else, so
# an edge re-created from its score alone loses nothing - Kuzu law 10 holds).
_REGARD_SCORE_TABLES = ("OPINION_OF", "TRUST_OF", "FEAR_OF", "ATTRACTION_TO")


def collapse_regard_dupes(conn):
    """Every (a, b) holding two or more edges of one regard table keeps ONE.

    The one kept is the first row of main.get_relations' own point read - what
    the dossier and the dialogue have shown all along (and, for the
    seed_default_regard doubling, the first glance it wrote over). Directed
    deletes only (Kuzu refuses an undirected DELETE); no transaction. Returns
    the number of pairs collapsed."""
    fixed = 0
    for table in _REGARD_SCORE_TABLES:
        res = conn.execute(
            f"MATCH (a:Character)-[r:{table}]->(b:Character) "
            "WITH a.id AS x, b.id AS y, count(r) AS n WHERE n > 1 "
            "RETURN x, y ORDER BY x, y")
        pairs = []
        while res.has_next():
            pairs.append(tuple(res.get_next()))
        for x, y in pairs:
            point = conn.execute(
                f"MATCH (a:Character {{id: $id_a}})-[r:{table}]->"
                f"(b:Character {{id: $id_b}}) RETURN r.score",
                {"id_a": x, "id_b": y})
            if not point.has_next():
                continue
            keep = point.get_next()[0]
            keep = int(keep) if keep is not None else 0
            conn.execute(
                f"MATCH (a:Character {{id: $a}})-[r:{table}]->"
                f"(b:Character {{id: $b}}) DELETE r", {"a": x, "b": y})
            conn.execute(
                f"MATCH (a:Character {{id: $a}}), (b:Character {{id: $b}}) "
                f"CREATE (a)-[:{table} {{score: $s}}]->(b)",
                {"a": x, "b": y, "s": keep})
            fixed += 1
    return fixed


def _mig_regard_dupes(conn):
    """Revision 15: collapse the doubled regard edges (collapse_regard_dupes)."""
    print(f"[doctor] regard-dupes: {collapse_regard_dupes(conn)} doubled "
          f"regard pair(s) collapsed")


def _mig_ruler_meetings(conn):
    """Revision 17: the rulers meet the rulers around them
    (ruler_circle.meet - ensure_has_met, absent edges only)."""
    from db import ruler_circle
    made = ruler_circle.meet(conn)
    ruler_circle.queue_thin(conn, made.get("thin"))
    print(f"[doctor] ruler-meetings: {made['pairs']} pair(s) introduced "
          f"among {made['rulers']} ruler(s)")


def _mig_threads_to_plots(conn):
    """Revision 18 (schemes C1): migrate legacy EventNode drama_thread rows for
    'feud' and 'poison_plot' onto PlotNode + IN_PLOT. Idempotent, NULL-safe,
    and reaction-free (no OPINION_OF / TRUST_OF / ESTEEM_OF mutation on old
    saves); open feuds never mint a secret plot_begun conspiracy deed."""
    import json
    from db import deeds, plots, skills
    from db import drama_engine as de

    de.ensure_schema(conn)
    plots.ensure_schema(conn)
    deeds.ensure_schema(conn)

    res = conn.execute(
        "MATCH (e:EventNode) "
        "WHERE e.type = 'drama_thread' "
        "AND e.template_key IN ['feud', 'poison_plot'] "
        "RETURN e.id, coalesce(e.template_key, ''), coalesce(e.subject_id, ''), "
        "coalesce(e.target_id, ''), coalesce(e.fort_id, ''), coalesce(e.state, ''), "
        "coalesce(e.abs_minute, 0), e.created_date, coalesce(e.detail, '{}') "
        "ORDER BY e.abs_minute ASC, e.id ASC"
    )
    rows = []
    while res.has_next():
        rows.append(res.get_next())

    migrated = 0
    for r in rows:
        eid = str(r[0] or "")
        tkey = str(r[1] or "")
        subj_id = str(r[2] or "")
        targ_id = str(r[3] or "")
        fort_id = str(r[4] or "")
        ev_state = str(r[5] or "")
        abs_min = r[6]
        created_date = r[7]
        detail_s = str(r[8] or "{}")
        if not eid or tkey not in de.FACADE_PLOT_KEYS:
            continue
        try:
            json.loads(detail_s)
        except Exception:
            detail_s = "{}"

        leader_exists = False
        leader_alive = False
        if subj_id:
            chk = conn.execute(
                "MATCH (c:Character {id: $c}) RETURN coalesce(c.is_dead, false)",
                {"c": subj_id},
            )
            if chk.has_next():
                leader_exists = True
                leader_alive = not bool(chk.get_next()[0])

        target_alive = False
        if targ_id:
            chk_t = conn.execute(
                "MATCH (c:Character {id: $c}) RETURN coalesce(c.is_dead, false)",
                {"c": targ_id},
            )
            if chk_t.has_next():
                target_alive = not bool(chk_t.get_next()[0])

        cast_live = bool(leader_alive and target_alive and subj_id != targ_id)
        pkind, paim = de.FACADE_PLOT_KEYS[tkey]
        pstate = de._thread_state_to_plot_state(ev_state)
        if pstate in plots.ACTIVE_STATES and not cast_live:
            pstate = "abandoned"
        started_min = int(
            abs_min
            or ((created_date.toordinal() * 1440 + 360) if created_date is not None else 0)
        )
        ripe_days = 4 if tkey == "feud" else 6
        ripe_min = started_min + ripe_days * 1440
        secrecy = 0 if tkey == "feud" else 80
        try:
            strength = int(skills.skill_of(conn, subj_id, "intrigue") or 0) if subj_id else 0
        except Exception:
            strength = 0

        existing_plot = plots.get_plot(conn, eid)
        if existing_plot is None:
            conn.execute(
                "CREATE (:PlotNode {id: $id, kind: $kind, aim: $aim, "
                "target_id: $target_id, leader_id: $leader_id, court_id: $court_id, "
                "state: $state, started_min: $started_min, ripe_min: $ripe_min, "
                "last_step_min: $last_step_min, strength: $strength, "
                "secrecy: $secrecy, detail: $detail})",
                {
                    "id": eid,
                    "kind": str(pkind or ""),
                    "aim": str(paim or ""),
                    "target_id": targ_id,
                    "leader_id": subj_id,
                    "court_id": fort_id,
                    "state": str(pstate or "abandoned"),
                    "started_min": int(started_min or 0),
                    "ripe_min": int(ripe_min or 0),
                    "last_step_min": int(started_min or 0),
                    "strength": int(strength or 0),
                    "secrecy": int(secrecy or 0),
                    "detail": detail_s or "{}",
                },
            )
        elif existing_plot["state"] in plots.ACTIVE_STATES and not cast_live:
            plots.set_state(conn, eid, "abandoned")

        if pstate == "abandoned":
            conn.execute(
                "MATCH (e:EventNode) "
                "WHERE e.type = 'drama_beat' "
                "AND e.state IN ['scheduled', 'occurring'] "
                "AND e.thread_id = $tid "
                "SET e.state = 'stale'",
                {"tid": eid},
            )

        if leader_exists:
            have_edge = conn.execute(
                "MATCH (c:Character {id: $c})-[r:IN_PLOT]->(p:PlotNode {id: $p}) "
                "RETURN r.role ORDER BY r.role ASC LIMIT 1",
                {"c": subj_id, "p": eid},
            )
            if not have_edge.has_next():
                conn.execute(
                    "MATCH (c:Character {id: $c}), (p:PlotNode {id: $p}) "
                    "CREATE (c)-[:IN_PLOT {role: 'leader', job: $job, since_min: $since}]->(p)",
                    {
                        "c": subj_id,
                        "p": eid,
                        "job": "poisoner" if tkey == "poison_plot" else "",
                        "since": int(started_min or 0),
                    },
                )

        if tkey != "feud" and leader_exists:
            begun_id = f"deed_plot_begun_{eid}"
            sctx = {"backfill": True}
            deeds.record(
                conn,
                "plot_begun",
                subj_id,
                victim_id=targ_id,
                fort_id=fort_id,
                minute=started_min,
                ref_id=eid,
                deed_id=begun_id,
                teach_doers=False,
            )
            deeds.learn(
                conn,
                subj_id,
                begun_id,
                "did",
                started_min,
                feel=False,
                queue=False,
                sctx=sctx,
            )
            seen_knowers = {}
            for k_id, src, lmin in de.event_seen(conn, None, thread_id=eid):
                kid = str(k_id or "")
                if not kid or kid == subj_id:
                    continue
                via = "saw" if str(src or "") in ("eyewitness", "evidence") else "told"
                lm = int(lmin or started_min)
                prev = seen_knowers.get(kid)
                if prev is None:
                    seen_knowers[kid] = (via, lm)
                else:
                    best_via = "saw" if (prev[0] == "saw" or via == "saw") else "told"
                    best_min = min(prev[1], lm) if (prev[1] and lm) else (prev[1] or lm)
                    seen_knowers[kid] = (best_via, best_min)
            for kid, (via, lm) in sorted(seen_knowers.items()):
                deeds.learn(
                    conn,
                    kid,
                    begun_id,
                    via,
                    lm,
                    feel=False,
                    queue=False,
                    sctx=sctx,
                )

        conn.execute("MATCH (e:EventNode {id: $id}) DETACH DELETE e", {"id": eid})
        migrated += 1

    print(f"[doctor] threads-to-plots: {migrated} legacy thread(s) migrated")


def _rt_plot_cast(conn):
    """Abandon any active PlotNode whose leader lacks a live IN_PLOT(role='leader')
    character or whose target is dead/missing, and drop dead recruits/supporters.
    Closes the post-commit window between death_engine.kill's COMMIT and
    plots.on_character_death."""
    from db import plots

    if not plots._has_plot_schema(conn):
        return
    res = conn.execute(
        "MATCH (p:PlotNode) WHERE p.state IN ['brewing', 'ripe'] "
        "RETURN p.id, coalesce(p.leader_id, ''), coalesce(p.target_id, '') "
        "ORDER BY p.id ASC"
    )
    active = []
    while res.has_next():
        r = res.get_next()
        active.append((str(r[0] or ""), str(r[1] or ""), str(r[2] or "")))
    if not active:
        return

    pids = [pid for pid, _, _ in active if pid]
    if not pids:
        return

    live_leaders = set()
    res_l = conn.execute(
        "MATCH (c:Character)-[r:IN_PLOT]->(p:PlotNode) "
        "WHERE p.id IN $pids AND r.role = 'leader' "
        "AND coalesce(c.is_dead, false) = false "
        "RETURN p.id, c.id",
        {"pids": pids},
    )
    while res_l.has_next():
        p_id, c_id = res_l.get_next()
        live_leaders.add((str(p_id or ""), str(c_id or "")))

    tids = sorted({tid for _, _, tid in active if tid})
    live_targets = set()
    if tids:
        res_t = conn.execute(
            "MATCH (c:Character) WHERE c.id IN $ids "
            "AND coalesce(c.is_dead, false) = false "
            "RETURN c.id",
            {"ids": tids},
        )
        while res_t.has_next():
            live_targets.add(str(res_t.get_next()[0] or ""))

    conn.execute(
        "MATCH (c:Character)-[r:IN_PLOT]->(p:PlotNode) "
        "WHERE p.id IN $pids AND r.role IN ['recruit', 'supporter'] "
        "AND coalesce(c.is_dead, false) = true "
        "DELETE r",
        {"pids": pids},
    )

    bad_pids = [
        pid
        for pid, lid, tid in active
        if pid
        and (
            not lid
            or not tid
            or lid == tid
            or (pid, lid) not in live_leaders
            or tid not in live_targets
        )
    ]
    if not bad_pids:
        return

    conn.execute(
        "MATCH (p:PlotNode) WHERE p.id IN $ids SET p.state = 'abandoned'",
        {"ids": bad_pids},
    )
    try:
        conn.execute(
            "MATCH (e:EventNode) "
            "WHERE e.type = 'drama_beat' "
            "AND e.state IN ['scheduled', 'occurring'] "
            "AND e.thread_id IN $ids "
            "SET e.state = 'stale'",
            {"ids": bad_pids},
        )
    except Exception:
        pass
    print(f"[doctor] plot-cast: abandoned {len(bad_pids)} active plot(s) "
          f"with dead or missing cast")


REGISTRY = [
    # First, and deliberately NOT in the realm group: if the schema pass fails
    # the doctors below should still get their chance with whatever exists.
    Doctor("schema", BIRTH, _birth_schema),
    Doctor("realm", BIRTH, _birth_realm, group="realm"),
    Doctor("households", BIRTH, _birth_households, group="realm"),
    Doctor("social-fabric", BIRTH, _birth_social_fabric),
    Doctor("stars", BIRTH, _birth_stars, group="realm"),
    # After the courts exist (the chaplains it links) and before `dress`.
    Doctor("clergy", BIRTH, _birth_clergy),
    # The shire's sheriff, per county (C7): after the clergy, before `dress`.
    Doctor("sheriffs", BIRTH, _birth_sheriffs),
    # Every settlement's and village's reeve / mayor: after `sheriffs`, before `dress`.
    Doctor("reeves", BIRTH, _birth_reeves),
    # Additive keep crypts (z=-1) and church/chapel sextons: before `dress`.
    Doctor("crypts-sextons", BIRTH, _mig_crypts_sextons),
    # After the realm and the households: the souls they mint are dressed.
    Doctor("dress", BIRTH, _birth_dress),

    Doctor("physique", MIGRATION, _mig_physique, revision=1),
    Doctor("outfits", MIGRATION, _mig_outfits, revision=1),
    Doctor("castle-upgrade", KEEPS, _mig_castles, revision=CASTLE_LOFTS_REVISION),
    Doctor("trait-floor", MIGRATION, _mig_trait_floor, revision=1),
    Doctor("attendant-age", MIGRATION, _mig_attendant_age, revision=1),

    Doctor("weddings", MIGRATION, _mig_weddings, revision=2),

    Doctor("facial-hair", MIGRATION, _mig_facial_hair, revision=3),

    Doctor("outfit-values", MIGRATION, _mig_outfit_values, revision=4),
    Doctor("lover-acquaintance", MIGRATION, _mig_lover_acquaintance, revision=5),
    # 6 = secrets move into the Deed store (Crimes & Punishment C1)
    Doctor("secrets-to-deeds", MIGRATION, _mig_secrets_to_deeds, revision=6),
    # 6 also: an older world gets its church heads, bishops and chaplain
    # liaisons (the birth doctor `clergy` — idempotent, so one function).
    Doctor("clergy-backfill", MIGRATION, _birth_clergy, revision=6),
    # ...and its sheriffs (C7). Same revision as the clergy: this epic is not
    # yet merged, so no bump is needed - and a world stamped 6 before the
    # sheriffs existed is covered by shire_session.sheriff_of's lazy stamp.
    Doctor("sheriffs-backfill", MIGRATION, _birth_sheriffs, revision=6),

    # 7 = people counted and war engine strength caps re-snapshotted (Military options G2)
    Doctor("people_and_caps", MIGRATION, _mig_people_and_caps, revision=7),

    # 8 = rulers and heirs get a temperament (Realm Statecraft 1.1)
    Doctor("temperament", MIGRATION, _mig_temperament, revision=8),

    # 9 = every ruling house matched, its children promised (Realm Statecraft 3.1)
    Doctor("ruler-matches", MIGRATION, _mig_ruler_matches, revision=9),

    # 10 = ladies-in-waiting mistresses and officer-kin household roles
    Doctor("household-roles", MIGRATION, _mig_household_roles, revision=10),

    # 11 = existing deeds learn who was glad of them (matters epic B4)
    Doctor("glad-deeds", MIGRATION, _mig_glad_deeds, revision=11),

    # 12 = the Annals' skeleton (Past as Deeds D4); colour is lazy
    Doctor("annals", MIGRATION, _mig_annals, revision=ANNALS_REVISION),
    Doctor("houses", MIGRATION, _mig_houses, revision=HOUSES_REVISION),
    # After annals (the Deed store and its KNOWS_DEED edges must exist).
    Doctor("secret-knowers", MIGRATION, _mig_secret_knowers,
           revision=SECRET_KNOWERS_REVISION),
    Doctor("regard-dupes", MIGRATION, _mig_regard_dupes,
           revision=REGARD_DUPES_REVISION),

    # 15 = county stores, industries and barns seeded (Commodities P0)
    Doctor("econ-seed", MIGRATION, _mig_econ_seed,
           revision=ECON_SEED_REVISION),

    # 17 = rulers regard the rulers around them (world-titles)
    Doctor("ruler-meetings", MIGRATION, _mig_ruler_meetings,
           revision=RULER_REGARD_REVISION),

    # 18 = feud and poison_plot drama_threads move onto PlotNode + IN_PLOT (schemes C1)
    Doctor("threads-to-plots", MIGRATION, _mig_threads_to_plots,
           revision=PLOTS_MIGRATION_REVISION),

    # 19 = the lord's lovers' traits and every lover pair's origin deed (bf1031)
    Doctor("lover-origins", MIGRATION, _mig_lover_origins,
           revision=LOVER_ORIGINS_REVISION),

    # 20 = the secrets the opening exposed reach the lord's memory card
    Doctor("exposed-secrets", MIGRATION, _mig_exposed_secrets,
           revision=EXPOSED_SECRETS_REVISION),

    # 21 = an inn's guest chambers get their locks (inn-arrival W2a)
    Doctor("inn-chamber-locks", MIGRATION, _mig_inn_chamber_locks,
           revision=INN_KEYS_REVISION),

    # 22 = the keep's keys are items; the flavour household ring retired (W2b)
    Doctor("castle-keys", MIGRATION, _mig_castle_keys,
           revision=CASTLE_KEYS_REVISION),

    # 23 = non-Christian castle chapels & lazy-raised town holy fittings healed
    Doctor("holy-fittings", MIGRATION, _mig_holy_fittings,
           revision=HOLY_FITTINGS_REVISION),

    # 25 = overlapping doorway windows stripped & legacy craft shops upgraded
    Doctor("shop-doors", MIGRATION, _mig_shop_doors,
           revision=SHOP_DOORS_REVISION),

    # 26 = additive keep crypts (z=-1) & deterministic church/chapel sextons
    Doctor("crypts-sextons", MIGRATION, _mig_crypts_sextons,
           revision=CRYPTS_SEXTONS_REVISION),

    # main.py runs this band just before seat_lord_indoors.
    Doctor("journey-ghost", RUNTIME, _rt_journey_ghosts),
    Doctor("dress-undressed", RUNTIME, _rt_dress_undressed),
    Doctor("weather-seed", RUNTIME, _rt_weather_seed),
    Doctor("arms", RUNTIME, _rt_arms),
    Doctor("heralds", RUNTIME, _rt_heralds),
    Doctor("foreman", RUNTIME, _rt_foreman),
    Doctor("captains", RUNTIME, _rt_captains),
    Doctor("knights", RUNTIME, _rt_knights),
    Doctor("house-livery", RUNTIME, doctor_house_livery),
    Doctor("home-anchors", RUNTIME, _rt_home_anchors),
    Doctor("home-ids", RUNTIME, _rt_home_ids),
    Doctor("workplace-homes", RUNTIME, _rt_workplace_homes),
    Doctor("plot-cast", RUNTIME, _rt_plot_cast),
    Doctor("noble-lodging", RUNTIME, _rt_noble_lodging),
    Doctor("great-hall-benches", RUNTIME, _rt_great_hall_benches),
    Doctor("gaol-locks", RUNTIME, _rt_gaol_locks),
    Doctor("kin-web", RUNTIME, _rt_kin_web),
]


# ---------------------------------------------------------------------------
# the stamp — GameState.world_revision (DDL in db/schema.POST_BIRTH_MIGRATIONS)
# ---------------------------------------------------------------------------

def world_revision(conn):
    """How far this world has already been taken. 0 for anything forged before
    the doctors were declared, and for any world whose column is still absent."""
    try:
        res = conn.execute(
            "MATCH (g:GameState) RETURN coalesce(g.world_revision, 0)")
        if res.has_next():
            return int(res.get_next()[0] or 0)
    except Exception:
        pass                      # pre-migration world: everything is outstanding
    return 0


def stamp_revision_after(failed):
    """The revision a world may be stamped after a run in which the doctors in
    `failed` (Doctor objects, any phase order) raised or were skipped with
    their group: WORLD_REVISION when none failed, else one below the LOWEST
    failed doctor's revision, so the next boot's `due()` re-offers exactly that
    band (and anything above it) and nothing earlier. A failed migration used
    to be stamped as done and never ran again."""
    revs = [max(int(d.revision or 0), 1) for d in (failed or [])]
    if not revs:
        return int(WORLD_REVISION)
    return max(min(revs) - 1, 0)


def stamp_current(conn, revision=None):
    """Mark this world as having had every doctor declared so far.

    `revision` (default WORLD_REVISION) lets boot stamp short of current when
    a migration failed - see stamp_revision_after.

    The forge calls this after running the BIRTH phase, so a new world starts
    life owing nothing. Boot calls it after clearing whatever it was owed.

    Follows the `portraits` precedent in population_engine: an ALTER with a
    DEFAULT does not reliably populate a row that already exists, so the value
    is SET explicitly rather than trusted to the column default.
    """
    try:
        conn.execute("MATCH (g:GameState) SET g.world_revision = $r",
                     {"r": int(WORLD_REVISION if revision is None else revision)})
        return True
    except Exception as e:
        print(f"[doctor] could not stamp world_revision: {e}")
        return False


# ---------------------------------------------------------------------------
# the runner
# ---------------------------------------------------------------------------

def due(doctor, world_rev):
    """Has this world already had this doctor?

    MIGRATION is skipped once the world is stamped at or past the revision that
    introduced it — which is the entire point: a fresh world is stamped CURRENT
    in the forge and runs none of them, ever.

    BIRTH is gated the same way, and for a reason beyond speed: `ensure_rulers`'
    no-op path still calls `_seat_councils` for every title holder in the world,
    two queries each, on every boot forever. Skipping it outright is the only
    way to stop paying for a question already answered.
    """
    if doctor.phase == RUNTIME:
        return True
    return world_rev < max(doctor.revision, 1)


def run(conn, phase, world_rev=0, on_progress=None, failed=None):
    """Run one phase. Returns [(name, seconds)] in the order they ran.

    `failed`, if given a list, is appended with the Doctor of every pass that
    raised or was skipped because its group died, so a caller can refuse to
    stamp a failed migration as done (stamp_revision_after).

    Never raises: a doctor is a repair, and a repair that fails must not stop
    the game starting (or the forge finishing). Failures print and, if the
    doctor belongs to a group, skip the rest of that group.
    """
    timings = []
    dead_groups = set()
    todo = [d for d in REGISTRY if d.phase == phase and due(d, world_rev)]
    for i, d in enumerate(todo):
        if d.group and d.group in dead_groups:
            print(f"[doctor] {d.name} skipped: its group '{d.group}' already failed")
            if failed is not None:
                failed.append(d)
            continue
        if on_progress:
            try:
                on_progress(d.name, i, len(todo))
            except Exception:
                pass
        t0 = time.perf_counter()
        try:
            d.fn(conn)
        except Exception as e:
            if d.group:
                dead_groups.add(d.group)
            print(f"[doctor] {d.name} skipped: {e}")
            if failed is not None:
                failed.append(d)
        timings.append((d.name, time.perf_counter() - t0))
    return timings


def names(phase):
    """The doctors of a phase, in order — for a progress bar that wants to say
    what it is about to do before it does it."""
    return [d.name for d in REGISTRY if d.phase == phase]
