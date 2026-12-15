"""
offer_post_basic_probe.py - C6b Part 7, 'Offer a post' (the dispatch, the eligibility lifts, the mind lane).

  1. The label / alias: household_service is 'Offer a post', 'offer_post' is its alias.
  2. household_roles.eligible_posts_for lists real posts (each family asks its own engine) and
     offer_eligibility.one carries them in detail['posts'] beside the legacy detail['roles'].
  3. appoint_post fills a VACANT court post through take_into_service (serves nobody).
  4. A FILLED post offered by the player is NOT taken from its holder: a handoff is staged
     (diplomacy_state['post_handoffs']), the holder stays, the post cannot be promised twice;
     settle_handoff (the council's act) swaps them and mints office_handed_off.
  5. SEATED court staff are offered HIGHER posts only; promoted, the old post falls vacant.
  6. A servant is never offered a post (refused as holding a household post).
  7. THE MIND LANE: an enriched soul asked a post decides accept / refuse on the 'service_proposal'
     lane kind (the c6_opus_text section 3 prompt, no referee); a thin soul takes the formula at once.
  8. A rider's offer travels at the speed of word (the lane asks on ARRIVAL, not before).

Run via:
  backend\\.venv\\Scripts\\python.exe backend\\db\\run_probes.py --probe offer_post_basic_probe
"""
import datetime
import json
import os
import sys
import types

HERE = os.path.dirname(os.path.abspath(__file__))
BACKEND = os.path.dirname(HERE)
for p in (BACKEND, HERE):
    if p not in sys.path:
        sys.path.insert(0, p)

import kuzu  # noqa: E402
import offers_api  # noqa: E402
import offers_probe as op  # noqa: E402  (its world copy and soul minter)
from db import (  # noqa: E402
    contracts,
    diplomacy as dp,
    dungeon,
    household_generator as hg,
    household_roles as hr,
    lieges,
    name_knowledge,
    offer_eligibility as oe,
    offers,
    reaction_lane as rl,
    religion,
)

PASS = 0
FAIL = 0


def check(label, cond, detail=""):
    global PASS, FAIL
    if cond:
        PASS += 1
        print(f"  PASS  {label}" + (f" ({detail})" if detail else ""))
    else:
        FAIL += 1
        print(f"  FAIL  {label}" + (f" ({detail})" if detail else ""))


class Stub:
    """A stub model: the act is scripted; every prompt is kept."""

    def __init__(self):
        self.script = {}
        self.calls = []
        self.chat = types.SimpleNamespace(
            completions=types.SimpleNamespace(create=self._create))

    def _create(self, **kw):
        user = kw["messages"][1]["content"]
        kind = "service_proposal" if "accept, or refuse." in user else "?"
        self.calls.append((kind, user))
        ans = {"reasoning": "weighed it", "stance": "", "act": "", "line": ""}
        ans.update(self.script.get(kind) or {})
        msg = types.SimpleNamespace(content=json.dumps(ans))
        return types.SimpleNamespace(choices=[types.SimpleNamespace(message=msg)])


def main():
    tmp, db_path = op._copy_world()
    db = kuzu.Database(db_path)
    conn = kuzu.Connection(db)
    try:
        name_knowledge.ensure_schema(conn)
        religion.ensure_religions(conn)
        dp.configure(conn)
        dungeon.ensure_schema(conn)
        offers_api.configure(conn)

        today, today_ord = oe._norm_today(conn)
        pid = lieges.player_id(conn)
        p_fort = hr.fort_of(conn, pid)
        faith, _ = religion.religion_of(conn, pid)
        faith = faith or "rel_catholic"
        n = [0]

        def mint(name, age=34, gender="Male", noble=True, roles=None):
            n[0] += 1
            return op._mint_char(conn, f"ch_opb_{n[0]:02d}", name, age, gender, today,
                                 is_noble=noble, roles=roles, loc_id=p_fort, faith_id=faith)

        def holder_of(key):
            return hr._staff_holder(conn, p_fort, key)[0]

        # ------------------------------------------------------------ 1. label and alias
        print("\n--- 1. label and alias ---")
        check("household_service is labelled 'Offer a post'",
              offers.OFFER_LABELS["household_service"] == "Offer a post"
              and offers.label_for("household_service") == "Offer a post")
        check("'offer_post' is an alias of household_service",
              oe.canonical_kind("offer_post") == "household_service"
              and offers.OFFER_TO_CONTRACT_KIND["household_service"] == "service")

        # ------------------------------------------------------------ 2. the posts listed
        print("\n--- 2. eligible_posts_for ---")
        a = mint("Aldred the Learned")
        posts = hr.eligible_posts_for(conn, pid, a, today)
        keys = [p["post_key"] for p in posts]
        need = {"post_key", "family", "role", "seat", "fort_id", "target_tids", "label", "skill",
                "filled_by", "filled_name"}
        check("an adult resident noble is offered posts, each with the full shape, keys unique",
              posts and all(need <= set(p) for p in posts) and len(keys) == len(set(keys)), str(keys))
        check("court staff posts are listed (physician, tutor, ...)",
              any(k.startswith("staff:") for k in keys), str(keys))
        check("a master-of-hounds label shows for the huntsman",
              next((p["label"] for p in posts if p["post_key"] == "staff:huntsman"), "Master of Hounds")
              == "Master of Hounds")
        one = oe.one(conn, pid, a, "household_service", today)
        check("oe.one is ok and carries detail['posts'] beside the legacy detail['roles']",
              one["ok"] and [p["post_key"] for p in one["detail"]["posts"]] == keys
              and "roles" in one["detail"], str(one)[:200])

        # ------------------------------------------------------------ 3. a vacant post
        print("\n--- 3. a vacant court post ---")
        vac = next((p["post_key"].split(":")[1] for p in posts
                    if p["family"] == "staff" and not p["filled_by"]), None)
        if vac is None:           # every staff post is filled in this world: vacate the physician
            old = holder_of("physician")
            if old:
                hr._strip_staff_titles(conn, old)
            vac = "physician"
        r = hr.appoint_post(conn, pid, a, f"staff:{vac}", today_ord)
        row = op.we._rows(conn, "MATCH (c:Character {id: $c}) RETURN c.roles, coalesce(c.serves_cid, '')",
                          {"c": a})[0]
        check("appoint_post seats him in the vacant staff post (title on, serves nobody, in the keep)",
              r["ok"] and hg.role_key_of(row[0]) == vac and row[1] == ""
              and holder_of(vac) == a and hr.fort_of(conn, a) == p_fort, str(r)[:300])

        # ------------------------------------------------------------ 4. a filled post
        print("\n--- 4. a filled post stages a handoff ---")
        b = mint("Berengar the Clerk")
        c3 = mint("Cuthbert the Scribe")
        pb = [p for p in hr.eligible_posts_for(conn, pid, b, today) if p["post_key"] == f"staff:{vac}"]
        check("the filled post is listed for the second candidate with its holder named",
              pb and pb[0]["filled_by"] == a and pb[0]["filled_name"], str(pb))
        r = hr.appoint_post(conn, pid, b, f"staff:{vac}", today_ord)
        check("the player's filled post is NOT taken: a handoff is staged, the holder stays",
              r["ok"] and r.get("deferred_to_council") and r.get("handoff_id")
              and holder_of(vac) == a, str(r)[:300])
        hid = r.get("handoff_id")
        hf = hr.get_handoff(conn, hid) or {}
        check("the handoff record (outgoing, incoming, post, state open) is in the one store",
              hf.get("state") == "open" and hf.get("outgoing_cid") == a and hf.get("incoming_cid") == b
              and hf.get("post_key") == f"staff:{vac}" and hf.get("lord_id") == pid
              and any(h["id"] == hid for h in hr.open_handoffs(conn, pid)), str(hf)[:300])
        check("the same filled post is not offered to a second soul while it is promised",
              f"staff:{vac}" not in [p["post_key"] for p in hr.eligible_posts_for(conn, pid, c3, today)]
              and not hr.appoint_post(conn, pid, c3, f"staff:{vac}", today_ord)["ok"])
        r = hr.settle_handoff(conn, hid, today_ord)
        deed = op.we._rows(conn, "MATCH (d:Deed) WHERE d.kind = 'office_handed_off' RETURN d.id")
        check("the council settles it: the new holder sits, the old one lost the title, the deed is minted, the record closed",
              r["ok"] and holder_of(vac) == b and not [x for x in hr._char_map(conn, [a])[a]["roles"]
                                                       if x in ("Physician", "Jester", "Tutor", "Huntsman",
                                                                "Falconer", "Advisor")]
              and deed and (hr.get_handoff(conn, hid) or {}).get("state") == "settled"
              and not hr.open_handoffs(conn, pid), str(r)[:300] + str(deed))

        # ------------------------------------------------------------ 5. promotion
        print("\n--- 5. seated staff are offered higher posts only ---")
        up = hr.eligible_posts_for(conn, pid, b, today)
        fams = {p["family"] for p in up}
        check("a seated staffer is offered no staff or service post",
              not (fams & {"staff", "service"}), str(fams))
        one = oe.one(conn, pid, b, "household_service", today)
        check("his offer is not refused as 'already in household' - the posts decide",
              one["ok"] or "holds a household post" not in one["reason"], str(one)[:200])
        if up:
            pick = up[0]
            r = hr.appoint_post(conn, pid, b, pick, today_ord, via_council=True)
            check("promoted through the post's own door; his old post falls vacant (waits)",
                  r["ok"] and r["vacated_post"] == vac and holder_of(vac) == "",
                  f"{pick['post_key']}: {str(r)[:300]}")
        else:
            print("        (5 promotion skipped: no higher post is open in this world)")

        # ------------------------------------------------------------ 6. servants
        print("\n--- 6. servants never come through this door ---")
        cook = mint("Cook Wat", noble=False, roles=["Resident", "Household", "Cook"])
        one = oe.one(conn, pid, cook, "household_service", today)
        check("a seated servant is refused as holding a household post",
              not one["ok"] and "household post" in one["reason"], str(one)[:200])

        # ------------------------------------------------------------ 7. the mind lane
        print("\n--- 7. the mind lane ---")
        stub = Stub()
        rl.reset()
        rl.CLIENT_OVERRIDE = stub

        def pump(extra=0):
            now = contracts._now(conn) + extra
            got = rl.take(conn, now, ())
            if got is None:
                return None
            entry, packet = got
            rl.claim(entry, now)
            rl.run_job(stub, entry, packet)
            return rl.apply_pending(conn, None)

        def enrich(cid, flag=True):
            conn.execute("MATCH (c:Character {id: $c}) SET c.is_placeholder = $f", {"c": cid, "f": not flag})

        def post_of(who):
            return hg.role_key_of(hr._char_map(conn, [who])[who]["roles"])

        def contract_state(iid):
            inst = dp.load_state(conn)["instruments"].get(iid) or {}
            c = contracts.contract_of(inst) or {}
            return c.get("state"), inst

        free = [p["post_key"].split(":")[1] for p in hr.eligible_posts_for(conn, pid, mint("Probe Spare"), today)
                if p["family"] == "staff" and not p["filled_by"]]
        if len(free) < 3:         # vacate staff until three posts stand open
            for k in ("physician", "jester", "tutor", "falconer", "huntsman", "advisor"):
                h = holder_of(k)
                if h:
                    hr._strip_staff_titles(conn, h)
                if k not in free:
                    free.append(k)
                if len(free) >= 3:
                    break
        d1, d2, d3 = mint("Dunstan Enriched"), mint("Eadwig Enriched"), mint("Fulk Thin")
        for who in (d1, d2):
            enrich(who)
        conn.execute("MATCH (c:Character {id: $c}) SET c.is_placeholder = true", {"c": d3})
        stub.script["service_proposal"] = {"act": "accept"}
        r1 = offers.make(conn, pid, d1, "household_service", {"post": f"staff:{free[0]}"}, "parley", today_ord)
        iid1 = r1.get("contract_id")
        st1, inst1 = contract_state(iid1)
        cp1 = contracts.party(contracts.contract_of(inst1), d1) or {}
        check("an enriched soul asked face to face WAITS on the lane (marker, unanswered, not yet in the post)",
              r1.get("ok") and (cp1.get("mind") or {}).get("kind") == "service_proposal"
              and not cp1.get("answered") and post_of(d1) != free[0], str(cp1)[:300])
        pump()
        user = next((u for k, u in stub.calls if k == "service_proposal"), "")
        check("his prompt is the c6_opus_text section 3 text (post named, face to face, accept or refuse)",
              "offers you the post of" in user and "asks it of you to your face." in user
              and "Weigh it as yourself:" in user and "Answer it with an act: accept, or refuse." in user
              and "Your first thought is to" in user, user[:500])
        for _ in range(3):
            if contract_state(iid1)[0] != "open":
                break
            pump(1440)
        st1, inst1 = contract_state(iid1)
        check("he said accept: the contract sealed and he holds the post (no referee)",
              st1 == "sealed" and post_of(d1) == free[0] and holder_of(free[0]) == d1, f"{st1} {post_of(d1)}")
        stub.script["service_proposal"] = {"act": "refuse"}
        r2 = offers.make(conn, pid, d2, "household_service", {"post": f"staff:{free[1]}"}, "parley", today_ord)
        iid2 = r2.get("contract_id")
        pump(1440)
        for _ in range(3):
            if contract_state(iid2)[0] == "open":
                pump(1440)
        st2, _i = contract_state(iid2)
        check("he said refuse where the formula may have said yes: refused, the post stays vacant",
              st2 in ("refused", "void") and holder_of(free[1]) == "" and post_of(d2) != free[1], f"{st2}")
        calls0 = len(stub.calls)
        r3 = offers.make(conn, pid, d3, "household_service", {"post": f"staff:{free[2]}"}, "parley", today_ord)
        st3, inst3 = contract_state(r3.get("contract_id"))
        cp3 = contracts.party(contracts.contract_of(inst3), d3) or {}
        check("a thin (placeholder) soul takes the formula at once: never queued, never asked",
              r3.get("ok") and not cp3.get("mind") and len(stub.calls) == calls0
              and not [e for e in rl.pending(d3)], str(cp3)[:200])

        # ------------------------------------------------------------ 8. the rider
        print("\n--- 8. by rider, at the speed of word ---")
        e1 = mint("Godric Enriched")
        enrich(e1)
        stub.script["service_proposal"] = {"act": "accept"}
        free2 = [p for p in hr.eligible_posts_for(conn, pid, e1, today) if p["family"] == "staff" and not p["filled_by"]]
        if free2:
            r4 = offers.make(conn, pid, e1, "household_service", {"post": free2[0]["post_key"]}, "letter", today_ord)
            _s, inst4 = contract_state(r4.get("contract_id"))
            cp4 = contracts.party(contracts.contract_of(inst4), e1) or {}
            check("a rider's offer is not asked before it arrives (no marker, nothing queued, not in the post)",
                  r4.get("ok") and int(r4.get("arrive_day") or 0) >= today_ord
                  and not cp4.get("mind") and not rl.pending(e1) and post_of(e1) != free2[0]["role"].lower(),
                  str(r4)[:200])
        else:
            print("        (8 skipped: no vacant staff post left)")
        rl.CLIENT_OVERRIDE = None
        rl.reset()

        # ------------------------------------------------------------ 9. NPC parity
        print("\n--- 9. NPC houses offer posts by the same door ---")
        try:
            made = offers.npc_offer_posts_step(conn, today_ord + 30)
            ok_step = isinstance(made, int) and made >= 0
        except Exception as exc:
            made, ok_step = str(exc), False
        check("npc_offer_posts_step runs over the world's houses and returns the offers made",
              ok_step, str(made))
    finally:
        try:
            conn.close()
        except Exception:
            pass
    print(f"\n{PASS} passed, {FAIL} failed")
    sys.exit(0 if FAIL == 0 else 1)


if __name__ == "__main__":
    main()
