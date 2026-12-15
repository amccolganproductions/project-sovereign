"""THE MASTER OF WORKS: one standing foreman at the PLAYER's seat (townlay P6, R8 / D12).

Data and mechanics only - no prompt text. The post is never a character per job and never
at an NPC fort (NPC lords survey on their steward's skill alone): `ensure_player_foreman`
mints ONE man at the player's seat fort, through `household_generator.hire_replacement`
(`force=True` is the one door that gets past the player's-seat "posts wait for the lord"
rule). He is a household officer: a bed (`knights.assign_bed_for`, as take_into_service
gives), a station, and a day row in `schedule_model.CASTLE_DAY`. He holds the role string
`FOREMAN_ROLE`; `role_key_of` reads it as the catalog key "foreman" (counts zero, so no
top-up ever mints one and no rng is drawn).

A post the lord dismissed, or whose man died, STAYS vacant (it waits for the player's
appointment, `household_roles` staff post): the mint is recorded per fort in the finance
state (`state["foreman"]["forts"]`) and never repeated for that fort. A new seat gets its
one man on the next boot. The state key is read-only elsewhere."""
FOREMAN_KEY = "foreman"
FOREMAN_ROLE = "Master of Works"


def _rows(conn, q, p=None):
    res = conn.execute(q, p or {})
    out = []
    while res.has_next():
        out.append(res.get_next())
    return out


def _one(conn, q, p=None):
    r = _rows(conn, q, p)
    return r[0] if r else None


def seat_of(conn, lord_cid):
    """The fort `lord_cid`'s household keeps. The player: the seat fort of his top title (he may
    be abroad when asked), else where he lives; an NPC lord: where he lives. '' when none."""
    if not lord_cid:
        return ""
    from db import household_roles as hr
    from db import knights
    try:
        if lord_cid == knights.player_id(conn):
            tid = knights.top_title_of(conn, lord_cid)
            fort = knights.seat_fort_of(conn, tid, holder_cid=lord_cid) if tid else ""
            if fort:
                return fort
    except Exception:
        pass
    return hr.fort_of(conn, lord_cid) or ""


def of_lord(conn, lord_cid):
    """The living Master of Works of `lord_cid`'s household: {"cid", "name", "fort_id"} or None.
    Looked up where the lord keeps house (his seat, and where he stands if that differs)."""
    from db import household_roles as hr
    forts = []
    for f in (seat_of(conn, lord_cid), hr.fort_of(conn, lord_cid) or ""):
        if f and f not in forts:
            forts.append(f)
    for fort in forts:
        cid, name = hr._staff_holder(conn, fort, FOREMAN_KEY)
        if cid:
            return {"cid": cid, "name": name, "fort_id": fort}
    return None


def skill_of(conn, lord_cid):
    """The foreman's stewardship (0-20); 0 when the post is vacant (no bonus, no surveys)."""
    fm = of_lord(conn, lord_cid)
    if not fm:
        return 0
    from db import skills
    return int(skills.skill_of(conn, fm["cid"], "stewardship"))


def _minted_forts(state):
    rec = state.get("foreman") if isinstance(state, dict) else None
    return list((rec or {}).get("forts") or []) if isinstance(rec, dict) else []


def ensure_player_foreman(conn):
    """Idempotent boot hook: seat the player's one Master of Works if none has ever been seated
    at his current seat fort. -> the new man's cid, or '' (already seated, post left vacant by
    the lord, no player, or no seat yet). Never raises into the boot."""
    try:
        from db import finance_engine as fe
        from db import knights
        from db.household_generator import hire_replacement, _game_date
        pid = knights.player_id(conn)
        fort = seat_of(conn, pid) if pid else ""
        if not fort:
            return ""
        if of_lord(conn, pid):
            state = fe._load_state(conn)
            forts = _minted_forts(state)
            if fort not in forts:        # a man already seated (appointed): the post was filled
                state["foreman"] = {"forts": forts + [fort]}
                fe._save_state(conn, state)
            return ""
        state = fe._load_state(conn)
        forts = _minted_forts(state)
        if fort in forts:
            return ""                    # minted before: dismissed or dead, it waits for the lord
        cid = hire_replacement(conn, fort, FOREMAN_KEY, f"foreman|{fort}",
                               as_of_date=_game_date(conn), force=True)
        if not cid:
            return ""
        try:
            knights.assign_bed_for(conn, cid, knights.keep_of_fort(conn, fort) or fort)
        except Exception as exc:
            print(f"[foreman] bed skipped for {cid}: {exc}")
        state = fe._load_state(conn)
        state["foreman"] = {"forts": _minted_forts(state) + [fort]}
        fe._save_state(conn, state)
        print(f"[foreman] Master of Works seated at {fort}: {cid}")
        return cid
    except Exception as exc:
        print(f"[foreman] ensure_player_foreman skipped: {exc}")
        return ""


def dismiss(conn, lord_cid):
    """Put the Master of Works out of his post: he keeps his place in the household as a
    resident and the post stays vacant until the lord names another. -> his cid, or ''."""
    fm = of_lord(conn, lord_cid)
    if not fm:
        return ""
    row = _one(conn, "MATCH (c:Character {id: $id}) RETURN c.roles", {"id": fm["cid"]})
    roles = [r for r in list((row or [[]])[0] or []) if r != FOREMAN_ROLE]
    conn.execute("MATCH (c:Character {id: $id}) SET c.roles = $r",
                 {"id": fm["cid"], "r": roles or ["Resident"]})
    return fm["cid"]


def works_masters(conn, lord_cid):
    """The masters of the works in `lord_cid`'s counties, who may be named foreman:
    [{"cid", "name", "kind", "county_id", "industry_id"}], by county and industry id. Built
    industries only; a vacant row has no master."""
    from db import econ
    try:
        from db import conversion
        held = {c for c, _t in conversion.held_counties(conn, lord_cid)} or None
    except Exception:
        held = None            # a duke holds no Count title directly: every county is looked at
    st = econ.load(conn)
    out = []
    for cid_c in sorted(st.get("counties") or {}):
        if held is not None and cid_c not in held:
            continue
        for ind in (st["counties"][cid_c].get("industries") or []):
            m = str(ind.get("master_cid") or "")
            if not m or int(ind.get("vacant_since") or 0) > 0 or int(ind.get("level") or 0) <= 0:
                continue
            row = _one(conn, "MATCH (c:Character {id: $id}) WHERE coalesce(c.is_dead, false) = false "
                             "RETURN c.name", {"id": m})
            if row:
                out.append({"cid": m, "name": row[0] or "", "kind": str(ind.get("kind") or ""),
                            "county_id": cid_c, "industry_id": str(ind.get("id") or "")})
    return out


def vacate_industry_of(conn, cid, day_ord):
    """A works master taken into the household leaves his works: every industry row he masters
    falls vacant (the succession lane then fills it, as when a master dies). -> the number of
    rows vacated. The same shape econ_step.roll_call_day uses."""
    from db import econ, econ_step
    st = econ.load(conn)
    n = 0
    for cid_c in sorted(st.get("counties") or {}):
        for ind in (st["counties"][cid_c].get("industries") or []):
            if str(ind.get("master_cid") or "") != cid or int(ind.get("vacant_since") or 0) > 0:
                continue
            ind["vacant_since"] = int(day_ord)
            econ_step._schedule_succession(conn, st, ind, int(day_ord), vacated_cid=cid)
            n += 1
    if n:
        econ.save(conn, st)
    return n


# ---------------------------------------------------------------------------
# WHAT THE WORKS ARE, AS FACTS (P6 phase 4; R8, R9). Data for the talk turn,
# never speech: main.py frames them (ddp.DYN_SHOP_WORKS_HEADER for the Master of
# Works, ddp.DYN_LOCAL_WORKS for a soul's own place). Hidden sites are read
# anonymously: no soul learns a site from these lines that the land keeps hidden.
# ---------------------------------------------------------------------------

def _is_foreman(conn, npc_cid):
    row = _one(conn, "MATCH (c:Character {id: $id}) RETURN c.roles", {"id": npc_cid})
    roles = [str(r).strip().lower() for r in ((row[0] if row else None) or [])]
    return FOREMAN_ROLE.lower() in roles


def _goods_words(keys):
    return ", ".join(str(k).replace("_load", "").replace("_", " ") for k in sorted(keys or ()))


def _work_name(key):
    from db import finance_works as fw
    spec = fw.WORKS.get(key) or {}
    return str(spec.get("name") or key)


def _held_counties(conn, lord_cid):
    return [r[0] for r in _rows(
        conn, "MATCH (c:Character {id: $p})-[:HOLDS_TITLE]->(t:TitleNode)-[:CAPITAL_LOCATION]->"
              "(l:LocationNode {type: 'County'}) RETURN DISTINCT l.id ORDER BY l.id",
        {"p": lord_cid})]


def works_lines(conn, npc_cid, limit=6):
    """The Master of Works' own knowledge: every work of his lord's counties under way (where, how
    far, what it waits on, unpaid), what stands and in what repair, and prospectors who are out.
    [] for anyone who does not hold the post."""
    try:
        if not npc_cid or not _is_foreman(conn, npc_cid):
            return []
        from db import finance_works as fw, knights, prospect
        lord = knights.player_id(conn)
        if not lord:
            return []
        # only the man who HOLDS the post (a soul carrying the role string without the post - a
        # dismissed foreman, a namesake elsewhere - learns nothing from it: night review 11-16)
        fm = of_lord(conn, lord)
        if not fm or fm.get("cid") != npc_cid:
            return []
        state = fw._load_state(conn)
        out, standing = [], []
        # The steward's start_work asks - never one he still holds back to raise
        # in person (finance_elbow): the master of works would preempt him (Neon
        # diff review 11-22). Each ask is matched to a held county below.
        try:
            from db import drama_engine as _de_f, finance_elbow as _fe_elbow
            _now_f = _de_f.now_abs(conn)
        except Exception:
            _fe_elbow, _now_f = None, None
        asks = []
        for _tid_f, gs in sorted((state.get("officer_goals") or {}).items()):
            g = (gs or {}).get("steward")
            if not g or g.get("kind") != "start_work":
                continue
            if _fe_elbow is not None and _fe_elbow.withheld(state, _tid_f, "steward", _now_f, g):
                continue
            asks.append(g)
        for cid in _held_counties(conn, lord):
            blob = fw._county_blob(conn, cid)
            cname = fw._county_name(conn, cid) or cid
            works = fw.works_of(blob)
            act = works.get("active")
            if act:
                where = str(act.get("where_text") or f"in {cname}")
                weeks, done = int(act.get("weeks") or 0), int(act.get("weeks_done") or 0)
                line = f"The {_work_name(act.get('key'))} {where}: {done} of {weeks} weeks of work done"
                if act.get("lacks"):
                    line += f"; it waits on {_goods_words(act['lacks'])}"
                if int(act.get("due_d") or 0) > 0:
                    line += "; the masons wait for their last pay"
                elif int(act.get("stalled") or 0) > 0:
                    line += "; it has stood idle for want of coin"
                note = ""
                try:
                    from db import construction_jobs as _cj_f
                    brief = _cj_f.site_brief_for_county(conn, cid) or {}
                    if brief.get("injury_name"):
                        note = f" {brief['injury_name']} was hurt on site and awaits your word."
                    elif act.get("no_worker") or brief.get("no_worker"):
                        note = " Work stands stalled for want of living hands."
                    elif act.get("frost_slow"):
                        note = " Frost slows the mortar to half pace."
                    elif int(brief.get("crew_active") or 0) > 0:
                        note = f" {brief['crew_active']} hands are working the site."
                except Exception:
                    pass
                out.append(line + "." + note)
            for ask in asks:
                ask_args = ask.get("args") or {}
                if ask_args.get("county_id") != cid or act or ask_args.get("key") not in fw.WORKS:
                    continue
                from db import finance_matters as _fmat
                where_t = _fmat.start_site(conn, state, ask_args, lord)[0]
                if where_t:     # the steward's pending ask, at the site works would give it
                    # a ship is built, not stood (Carbon review 11-22)
                    _verb_t = "it would be built" if ask_args["key"] == "cog" else "it would stand"
                    out.append(f"The steward asks to begin the "
                               f"{_work_name(ask_args['key'])}; {_verb_t} {where_t}.")
            for key, ent in sorted((works.get("built") or {}).items()):
                cond = int((ent or {}).get("condition", 100))
                state_w = ("in ruin" if cond <= 0 else "in poor repair" if cond < 50 else "in good repair")
                standing.append(f"the {_work_name(key)} in {cname}, {state_w}")
            try:
                pv = prospect.view_of(conn, state, lord, cid) or {}
                if pv.get("out"):
                    out.append(f"Prospectors are out in {cname}, looking for what the land hides.")
            except Exception:
                pass
        if standing:
            out.append("Standing: " + "; ".join(standing[:4]) + ".")
        return out[:limit]
    except Exception as exc:
        print(f"[foreman] works lines skipped: {exc}")
        return []


def folk_works_lines(conn, npc_cid, limit=2):
    """What every soul of a town or village knows of the works in its OWN place (R9): a work going
    up there and how long it has left, and the works that stand there (or lie in ruin). [] for a
    soul with no home place, or a home with no works."""
    try:
        if not npc_cid:
            return []
        from db import finance_works as fw, sites, town_character
        hid = sites.hidden_ids(conn, viewer_cid="")
        home = town_character._home_place(conn, npc_cid, hidden=hid)
        if not home:
            return []
        row = _one(conn, "MATCH (c:LocationNode {type: 'County'})-[:CONTAINS]->(s:LocationNode {id: $s}) "
                         "RETURN c.id ORDER BY c.id LIMIT 1", {"s": home})
        if not row:
            return []
        works = fw.works_of(fw._county_blob(conn, row[0]))
        out = []
        act = works.get("active")
        if act and str(act.get("place_id") or "") == home:
            left = max(0, int(act.get("weeks") or 0) - int(act.get("weeks_done") or 0))
            wn = _work_name(act.get("key"))
            out.append(f"the lord's masons are at work on {'the' if wn.endswith('s') else 'a'} {wn} here, "
                       f"about {left} weeks of work still to do")
        for key, ent in sorted((works.get("built") or {}).items()):
            ent = ent or {}
            places = list(ent.get("place_ids") or []) or [ent.get("place_id")]
            if home not in [str(p or "") for p in places]:
                continue
            cond = int(ent.get("condition", 100))
            wn = _work_name(key)
            pl = wn.endswith("s")          # "town walls", "mine works": a plural name
            out.append(f"the {wn} here {'lie' if pl else 'lies'} in ruin" if cond <= 0
                       else f"the {wn} here {'stand' if pl else 'stands'}" + (", in poor repair" if cond < 50 else ""))
        return out[:limit]
    except Exception as exc:
        print(f"[foreman] folk works lines skipped: {exc}")
        return []
