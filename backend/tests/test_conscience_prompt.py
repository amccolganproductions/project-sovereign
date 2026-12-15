"""Pure-Python unit tests for db/conscience_prompt.py and DYN_CONSCIENCE_* templates.

Runs standalone in <1s without opening any Kuzu world database:
    "c:\\Users\\afoot\\Documents\\Project Sovereign\\backend\\.venv\\Scripts\\python.exe" tests/test_conscience_prompt.py
"""
from __future__ import annotations

import ast
import os
import re
import sys
import types
import unittest

BACKEND_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if BACKEND_DIR not in sys.path:
    sys.path.insert(0, BACKEND_DIR)

import dialogue_dynamic_ext as ddx  # noqa: E402
from db import conscience_prompt as cp  # noqa: E402
from db import justice_model as jm  # noqa: E402
from db import religion_catalog as rc  # noqa: E402


# ---------------------------------------------------------------------------
# Lightweight fake Kuzu connection for DB-layer tests (zero world files!)
# ---------------------------------------------------------------------------

class _FakeResult:
    def __init__(self, rows):
        self._rows = list(rows or [])
        self._idx = 0

    def has_next(self):
        return self._idx < len(self._rows)

    def get_next(self):
        row = self._rows[self._idx]
        self._idx += 1
        return row


class FakeConn:
    """In-memory mock Kuzu connection answering the exact read-only queries
    used by conscience_prompt and the helper modules it calls."""

    def __init__(self):
        self.chars: dict[str, dict] = {}
        self.edges: dict[str, list[tuple]] = {
            "MARRIED_TO": [],
            "CONCUBINE_OF": [],
            "IS_LOVER": [],
            "BETROTHED_TO": [],
            "IS_FRIEND": [],
            "IS_PARENT_OF": [],
            "IS_CHILD_OF": [],
            "OPINION_OF": [],
            "TRUST_OF": [],
            "ATTRACTION_TO": [],
            "FEAR_OF": [],
            "FOLLOWS_RELIGION": [],
            "SECRETLY_FOLLOWS": [],
            "LOCATED_IN": [],
            "CONTAINS": [],
            "HOLDS_TITLE": [],
            "DE_FACTO_VASSAL_OF": [],
            "CAPITAL_LOCATION": [],
            "STATE_RELIGION": [],
        }
        self.locs: dict[str, dict] = {}
        self.titles: dict[str, dict] = {}
        self.plots: dict[str, dict] = {}
        self.queries: list[str] = []
        self.fail_lazy_justice_cols: bool = False

    def add_char(self, cid: str, **props):
        base = {
            "id": cid, "name": cid, "gender": "Female", "sexuality": "Heterosexual",
            "is_noble": False, "is_dead": False, "roles": ["Resident"],
            "visible_traits": [], "hidden_traits": [], "values": [],
            "soul": "", "oft_guilty": 0, "outlawed": False,
            "serves_cid": "", "council_of": "", "dob": None, "gold": 100,
        }
        base.update(props)
        self.chars[cid] = base

    def add_loc(self, lid: str, ltype: str, name: str = "", parent: str = ""):
        self.locs[lid] = {"id": lid, "type": ltype, "name": name or lid}
        if parent:
            self.edges["CONTAINS"].append((parent, lid))

    def set_county_faith(self, county_id: str, faith_id: str, title_id: str = "t_county"):
        self.titles[title_id] = {"id": title_id, "tier": "Count", "independent_since": 0}
        self.edges["CAPITAL_LOCATION"].append((title_id, county_id))
        self.edges["STATE_RELIGION"].append((title_id, faith_id))

    def execute(self, query: str, params=None):
        p = params or {}
        q = " ".join(str(query).split())
        self.queries.append(q)

        # Fail-closed guard: conscience_prompt must NEVER write
        upper = q.upper()
        if any(tok in upper for tok in ("CREATE ", "SET ", "DELETE ", "MERGE ", "ALTER ")):
            raise AssertionError(f"Write query attempted in read-only path: {q}")

        # Base-schema Character profile read (11 columns; lazy justice cols separate)
        if "RETURN c.name, c.gender, c.sexuality" in q:
            if "oft_guilty" in q or "outlawed" in q:
                raise AssertionError(f"Lazy columns must not be mixed into base Character query: {q}")
            c = self.chars.get(p.get("id"))
            if not c:
                return _FakeResult([])
            return _FakeResult([[
                c["name"], c["gender"], c["sexuality"], c["is_noble"],
                c["roles"], c["visible_traits"], c["hidden_traits"], c["values"],
                c["soul"], c["serves_cid"], c["council_of"],
            ]])

        # Separate lazy justice_engine._ALTERS read
        if "oft_guilty" in q and "outlawed" in q:
            if self.fail_lazy_justice_cols:
                raise RuntimeError("Binder exception: Cannot find property oft_guilty")
            c = self.chars.get(p.get("id"))
            if not c:
                return _FakeResult([])
            return _FakeResult([[c["oft_guilty"], c["outlawed"]]])

        if "RETURN c.name" in q and "Character {id: $id}" in q:
            c = self.chars.get(p.get("id"))
            return _FakeResult([[c["name"]]] if c else [])

        if "RETURN c.roles" in q:
            cid = p.get("c") or p.get("id")
            c = self.chars.get(cid)
            return _FakeResult([[c["roles"]]] if c else [])

        if "RETURN c.is_noble" in q or "coalesce(c.is_noble" in q:
            cid = p.get("c") or p.get("id")
            c = self.chars.get(cid)
            if not c:
                return _FakeResult([])
            if "'Player' IN c.roles" in q or '"Player" IN c.roles' in q:
                return _FakeResult([[c["is_noble"], "Player" in (c["roles"] or ())]])
            if "c.roles" in q:
                return _FakeResult([[c["is_noble"], c["roles"]]])
            return _FakeResult([[c["is_noble"]]])

        if "FOLLOWS_RELIGION" in q and "SECRETLY_FOLLOWS" not in q:
            cid = p.get("id") or p.get("c")
            rows = []
            for a, rid in self.edges["FOLLOWS_RELIGION"]:
                if a == cid:
                    rows.append([rid, rc.get(rid)["name"]])
            return _FakeResult(rows)

        if "SECRETLY_FOLLOWS" in q and "FOLLOWS_RELIGION" not in q:
            cid = p.get("id") or p.get("c")
            rows = [[rid] for a, rid in self.edges["SECRETLY_FOLLOWS"] if a == cid]
            return _FakeResult(rows)

        if "MARRIED_TO" in q:
            cid = p.get("id") or p.get("a") or p.get("b")
            rows = []
            for a, b in self.edges["MARRIED_TO"]:
                other = b if a == cid else (a if b == cid else None)
                if other and not (self.chars.get(other) or {}).get("is_dead"):
                    if "s.name" in q:
                        rows.append([other, (self.chars.get(other) or {}).get("name", other)])
                    elif "m.wed" in q:
                        rows.append([other, None])
                    else:
                        rows.append([other])
            return _FakeResult(rows)

        if "IS_LOVER" in q:
            cid = p.get("id")
            rows = []
            for a, b in self.edges["IS_LOVER"]:
                other = b if a == cid else (a if b == cid else None)
                if other and not (self.chars.get(other) or {}).get("is_dead"):
                    rows.append([other, (self.chars.get(other) or {}).get("name", other)])
            return _FakeResult(rows)

        if "CONCUBINE_OF" in q:
            a_id, b_id = p.get("a"), p.get("b")
            rows = []
            for k, pat in self.edges["CONCUBINE_OF"]:
                if (k == a_id and pat == b_id) or (k == b_id and pat == a_id):
                    rows.append([b_id])
            return _FakeResult(rows)

        if "BETROTHED_TO" in q:
            cid = p.get("id")
            rows = []
            for a, b in self.edges["BETROTHED_TO"]:
                other = b if a == cid else (a if b == cid else None)
                if other:
                    rows.append([other])
            return _FakeResult(rows)

        if "IS_FRIEND" in q:
            a_id, b_id = p.get("a"), p.get("b")
            for a, b in self.edges["IS_FRIEND"]:
                if (a == a_id and b == b_id) or (a == b_id and b == a_id):
                    return _FakeResult([[b_id]])
            return _FakeResult([])

        for tab in ("OPINION_OF", "TRUST_OF", "ATTRACTION_TO", "FEAR_OF"):
            if f":{tab}]" in q:
                a_id, b_id = p.get("a"), p.get("b")
                for a, b, sc in self.edges[tab]:
                    if a == a_id and b == b_id:
                        return _FakeResult([[sc]])
                return _FakeResult([])

        if "LOCATED_IN" in q:
            cid = p.get("id")
            rows = [[lid] for a, lid in self.edges["LOCATED_IN"] if a == cid]
            return _FakeResult(rows)

        if "LocationNode {id: $p}" in q and "RETURN l.type" in q:
            loc = self.locs.get(p.get("p"))
            return _FakeResult([[loc["type"]]] if loc else [])

        if "CONTAINS*1..6" in q:
            cur = p.get("p")
            visited = set()
            while cur and cur not in visited:
                visited.add(cur)
                if (self.locs.get(cur) or {}).get("type") == "County":
                    return _FakeResult([[cur]])
                parents = [par for par, ch in self.edges["CONTAINS"] if ch == cur]
                cur = parents[0] if parents else None
            return _FakeResult([])

        if "CAPITAL_LOCATION" in q and "STATE_RELIGION" in q:
            target_lid = p.get("id")
            rows = []
            for tid, lid in self.edges["CAPITAL_LOCATION"]:
                if target_lid and lid != target_lid:
                    continue
                for tid2, rid in self.edges["STATE_RELIGION"]:
                    if tid == tid2:
                        tier = (self.titles.get(tid) or {}).get("tier", "Count")
                        if "RETURN t.tier, r.id" in q:
                            rows.append([tier, rid])
                        else:
                            rows.append([lid, tier, rid])
            return _FakeResult(rows)

        if "MATCH (p:LocationNode)-[:CONTAINS]->(c:LocationNode)" in q:
            return _FakeResult([[par, ch] for par, ch in self.edges["CONTAINS"]])

        if "HOLDS_TITLE" in q:
            cid = p.get("c") or p.get("id")
            ids = p.get("ids")
            rows = []
            for c_id, tid in self.edges["HOLDS_TITLE"]:
                if cid and c_id != cid:
                    continue
                if ids is not None and c_id not in ids and tid not in ids:
                    continue
                tier = (self.titles.get(tid) or {}).get("tier", "Count")
                if "t.tier" in q:
                    rows.append([c_id, tid, tier])
                elif "RETURN h.id" in q:
                    rows.append([c_id])
                else:
                    rows.append([tid])
            return _FakeResult(rows)

        if "DE_FACTO_VASSAL_OF" in q:
            tid = p.get("t")
            rows = [[b] for a, b in self.edges["DE_FACTO_VASSAL_OF"] if a == tid]
            return _FakeResult(rows)

        if "IS_PARENT_OF" in q and "IS_CHILD_OF" not in q:
            return _FakeResult([[a, b] for a, b in self.edges["IS_PARENT_OF"]])

        if "IS_CHILD_OF" in q:
            return _FakeResult([[a, b] for a, b in self.edges["IS_CHILD_OF"]])

        return _FakeResult([])


# ---------------------------------------------------------------------------
# 1. Prompt Editor v2 & LLM Prompt Law hygiene tests
# ---------------------------------------------------------------------------

class TestPromptEditorV2AndLaws(unittest.TestCase):
    def test_ddx_conscience_templates_hygiene(self):
        src_path = os.path.join(BACKEND_DIR, "dialogue_dynamic_ext.py")
        with open(src_path, encoding="utf-8") as fh:
            tree = ast.parse(fh.read())

        conscience_consts = {}
        for node in tree.body:
            if (
                isinstance(node, ast.Assign)
                and len(node.targets) == 1
                and isinstance(node.targets[0], ast.Name)
                and node.targets[0].id.startswith("DYN_CONSCIENCE_")
            ):
                conscience_consts[node.targets[0].id] = node.value

        self.assertEqual(len(conscience_consts), 8)
        # No f-strings, no +, no .format — plain string literals only
        for cname, val in conscience_consts.items():
            self.assertIsInstance(val, ast.Constant, f"{cname} must be a plain string literal")
            self.assertIsInstance(val.value, str, f"{cname} must be a str")
            # No leading/trailing whitespace
            self.assertEqual(val.value, val.value.strip(), f"{cname} has edge whitespace")
            # No quoted example dialogue lines or prose bans
            self.assertNotIn('"', val.value, f"{cname} must not contain quoted dialogue examples")
            low = val.value.lower()
            for ban in ("do not ", "don't ", "must not ", "never do ", "forbidden to "):
                self.assertNotIn(ban, low, f"{cname} violates non-forbidding rule ({ban!r})")

        # Every DYN_CONSCIENCE_* constant registered exactly once with matching slots
        slot_re = re.compile(r"\{([A-Za-z_][A-Za-z0-9_]*)\}")
        all_ids = [e["id"] for e in ddx.EXT_REGISTRY]
        self.assertEqual(len(all_ids), len(set(all_ids)), "EXT_REGISTRY ids must be unique")

        reg_conscience = [e for e in ddx.EXT_REGISTRY if e["const"].startswith("DYN_CONSCIENCE_")]
        self.assertEqual(
            sorted(e["const"] for e in reg_conscience),
            sorted(conscience_consts.keys()),
            "Every DYN_CONSCIENCE_* must be registered in EXT_REGISTRY exactly once",
        )
        for entry in reg_conscience:
            text = getattr(ddx, entry["const"])
            found_slots = set(slot_re.findall(text))
            declared_slots = set(entry["slots"])
            self.assertEqual(found_slots, declared_slots, f"Slot mismatch on {entry['const']}")
            for key in ("id", "name", "group", "const", "when", "module"):
                self.assertTrue(entry.get(key), f"Missing {key} on {entry['const']}")
            self.assertEqual(entry["module"], "dialogue_dynamic_ext")

        # Must NOT have dropped DYN_CONSCIENCE_SECOND_THOUGHT (coordinator #9)
        self.assertFalse(hasattr(ddx, "DYN_CONSCIENCE_SECOND_THOUGHT"))

    def test_module_reads_ddx_through_module_and_live_edit_reaches_render(self):
        cp_path = os.path.join(BACKEND_DIR, "db", "conscience_prompt.py")
        with open(cp_path, encoding="utf-8") as fh:
            src = fh.read()
        self.assertIsNone(
            re.search(r"from\s+dialogue_dynamic_ext\s+import\s+(?!fill\b)", src),
            "conscience_prompt.py must never import DYN_* constants by name",
        )
        # Live template edit takes effect on next render_warning call
        f = cp.ConscienceFacts(
            action_kind="theft", action_label="stealing silver",
            crime_key="theft", crime_word="theft", forum="secular",
            court_name="the lord's hall moot", legal_consequences=("a fine of 15s",),
        )
        before = cp.render_warning(f)
        saved = ddx.DYN_CONSCIENCE_CLOSING
        ddx.DYN_CONSCIENCE_CLOSING = "CUSTOM CLOSING CHECK."
        try:
            after = cp.render_warning(f)
        finally:
            ddx.DYN_CONSCIENCE_CLOSING = saved
        self.assertIn("CUSTOM CLOSING CHECK.", after)
        self.assertNotIn("CUSTOM CLOSING CHECK.", before)
        self.assertEqual(cp.render_warning(f), before)

    def test_dropped_entrypoints_absent_per_scope(self):
        self.assertFalse(hasattr(cp, "build_act_warnings"))
        self.assertFalse(hasattr(cp, "match_emitted_act_warning"))
        self.assertFalse(hasattr(cp, "idle_choice_warning"))

    def test_line_budget_query_laws_and_output_conciseness(self):
        cp_path = os.path.join(BACKEND_DIR, "db", "conscience_prompt.py")
        with open(cp_path, encoding="utf-8") as fh:
            lines = fh.readlines()
        src = "".join(lines)
        # Hard code line budget from #14 (<= 400 lines)
        self.assertLessEqual(len(lines), 400, f"conscience_prompt.py is {len(lines)} lines (ceiling 400)")
        # Kuzu / Query laws: no LIMIT 1 without ORDER BY, no correlated EXISTS{}, no *0..
        for m in re.finditer(r"LIMIT\s+1\b", src):
            window = src[max(0, m.start() - 120):m.start()]
            self.assertIn("ORDER BY", window, f"LIMIT 1 without ORDER BY: {window!r}")
        self.assertNotIn("EXISTS{", src)
        self.assertNotIn("EXISTS {", src)
        self.assertNotIn("*0..", src)
        # Hard output conciseness budget: worst-case warning <= 3 tight sentences, 1 block
        worst = cp.warning_for_action(
            None, "ch_ymma", "intimacy", target_cid="ch_judith",
            witness_names=["Hilda", "Walter"], room_is_public=True,
            extra={
                "actor_dict": {
                    "name": "Ymma", "gender": "Female", "sexuality": "Heterosexual",
                    "visible_traits": ["Chaste", "Honest", "Loyal", "Zealous"],
                    "soul": '{"never_would": "I would never betray my husband"}',
                },
                "target_dict": {"name": "Lady Judith", "gender": "Female", "is_noble": True},
                "own_faith_id": "rel_catholic", "county_faith_id": "rel_catholic",
                "spouses": [("ch_orm", "Orm", 70, 30, 35)],
                "requester_cid": "ch_judith", "requester_name": "Lady Judith",
                "scores": {("FEAR_OF", "ch_ymma", "ch_judith"): 75},
            },
        )
        self.assertNotIn("\n", worst, "Warning must be 1 compact tail block")
        sents = [s for s in re.split(r"(?<=[.!?])\s+", worst.strip()) if s]
        self.assertLessEqual(len(sents), 3, f"Expected <=3 sentences, got {len(sents)}: {worst}")


# ---------------------------------------------------------------------------
# 2. Exhaustive 24 Formal Crimes test
# ---------------------------------------------------------------------------

class TestAll24FormalCrimes(unittest.TestCase):
    def test_formal_crimes_set_matches_justice_model(self):
        self.assertEqual(len(jm.CRIMES), 24)
        self.assertEqual(cp.FORMAL_CRIMES, set(jm.CRIMES.keys()))

    def test_every_one_of_24_crimes_evaluates_and_renders(self):
        for crime in sorted(jm.CRIMES.keys()):
            with self.subTest(crime=crime):
                t_gender = "Male" if crime == "against_nature" else "Female"
                facts = cp.evaluate_action(
                    None, "ch_actor", crime,
                    target_cid="ch_target",
                    extra={
                        "actor_dict": {
                            "name": "Wulf", "gender": "Male", "sexuality": "Heterosexual",
                            "is_noble": False, "visible_traits": ["Honest", "Just", "Chaste", "Compassionate"],
                        },
                        "target_dict": {"name": "Oswin" if t_gender == "Male" else "Edith", "gender": t_gender, "is_noble": False},
                        "own_faith_id": "rel_catholic",
                        "county_faith_id": "rel_catholic",
                        "church_court_active": True,
                    },
                )
                self.assertEqual(facts.crime_key, crime)
                self.assertTrue(facts.court_name, f"{crime} must name a court")
                self.assertTrue(facts.legal_consequences, f"{crime} must state consequences")
                txt = cp.render_warning(facts)
                self.assertTrue(txt, f"{crime} must render non-empty warning")
                self.assertIn(facts.crime_word, txt)
                self.assertIn(facts.court_name, txt)

    def test_intimacy_auto_classifies_fornication_vs_against_nature(self):
        f_opp = cp.evaluate_action(
            None, "ch_m", "intimacy", target_cid="ch_f",
            extra={
                "actor_dict": {"name": "Wulf", "gender": "Male", "sexuality": "Heterosexual"},
                "target_dict": {"name": "Edith", "gender": "Female"},
                "own_faith_id": "rel_catholic", "county_faith_id": "rel_catholic",
            },
        )
        self.assertEqual(f_opp.crime_key, "fornication")
        f_same = cp.evaluate_action(
            None, "ch_m", "intimacy", target_cid="ch_m2",
            extra={
                "actor_dict": {"name": "Wulf", "gender": "Male", "sexuality": "Heterosexual"},
                "target_dict": {"name": "Oswin", "gender": "Male"},
                "own_faith_id": "rel_catholic", "county_faith_id": "rel_catholic",
            },
        )
        self.assertEqual(f_same.crime_key, "against_nature")
        self.assertIn("unnatural vice", cp.render_warning(f_same))
        self.assertIn("drawn to women, not men", cp.render_warning(f_same))


# ---------------------------------------------------------------------------
# 3. All 10 Faiths & Two-Layer Jurisdiction vs Personal Faith tests
# ---------------------------------------------------------------------------

class TestAll10FaithsAndJurisdictions(unittest.TestCase):
    def test_sisters_of_the_moon_same_sex_in_catholic_county_downgrades_to_fornication(self):
        facts = cp.evaluate_action(
            None, "ch_sister", "intimacy",
            target_cid="ch_other_woman",
            extra={
                "actor_dict": {"name": "Sybil", "gender": "Female", "sexuality": "Homosexual", "visible_traits": ["Zealous"]},
                "target_dict": {"name": "Judith", "gender": "Female"},
                "own_faith_id": "rel_matriarchal",
                "county_faith_id": "rel_catholic",
                "church_court_active": True,
            },
        )
        # Personal faith: NO sin, NO Zealous trait clash!
        self.assertEqual(facts.faith_sins, ())
        self.assertNotIn("Zealous", facts.conflicting_traits)
        self.assertTrue(facts.faith_exempt_note)
        # Local law: downgraded from against_nature -> fornication!
        self.assertEqual(facts.crime_key, "fornication")
        self.assertEqual(facts.court_name, "the Archdeacon's church court")
        txt = cp.render_warning(facts)
        self.assertIn("Sisters of the Moon", txt)
        self.assertIn("holds no sin", txt)
        self.assertIn("fornication", txt)
        self.assertNotIn("unnatural vice", txt)
        self.assertNotIn("excommunication", txt)  # fornication is sev 2 < 3

    def test_sisters_of_the_moon_same_sex_in_lunar_county_is_silent(self):
        txt = cp.warning_for_action(
            None, "ch_sister", "intimacy",
            target_cid="ch_other_woman",
            extra={
                "actor_dict": {"name": "Sybil", "gender": "Female", "sexuality": "Homosexual", "visible_traits": ["Zealous"]},
                "target_dict": {"name": "Judith", "gender": "Female"},
                "own_faith_id": "rel_matriarchal",
                "county_faith_id": "rel_matriarchal",
            },
        )
        self.assertEqual(txt, "")

    def test_sisters_of_the_moon_straight_woman_in_lunar_county_warns_orientation_only(self):
        facts = cp.evaluate_action(
            None, "ch_sister", "intimacy",
            target_cid="ch_other_woman",
            extra={
                "actor_dict": {"name": "Sybil", "gender": "Female", "sexuality": "Heterosexual"},
                "target_dict": {"name": "Judith", "gender": "Female"},
                "own_faith_id": "rel_matriarchal",
                "county_faith_id": "rel_matriarchal",
            },
        )
        self.assertEqual(facts.crime_key, "")
        self.assertEqual(facts.faith_sins, ())
        self.assertIn("drawn to men, not women", facts.orientation_conflict)
        txt = cp.render_warning(facts)
        self.assertIn("drawn to men, not women", txt)
        self.assertNotIn("church court", txt)

    def test_catholic_married_in_norse_county_no_local_crime_but_faith_and_spouse(self):
        facts = cp.evaluate_action(
            None, "ch_ymma", "intimacy",
            target_cid="ch_lord",
            extra={
                "actor_dict": {"name": "Ymma", "gender": "Female", "sexuality": "Heterosexual", "visible_traits": ["Chaste"]},
                "target_dict": {"name": "Ulf", "gender": "Male"},
                "own_faith_id": "rel_catholic",
                "county_faith_id": "rel_norse",
                "spouses": [("ch_orm", "Orm", 55, 35)],
            },
        )
        self.assertEqual(facts.crime_key, "")
        self.assertEqual(facts.local_exempt_wrong, "adultery")
        self.assertIn("adultery", facts.faith_sins)
        self.assertIn("Chaste", facts.conflicting_traits)
        txt = cp.render_warning(facts)
        self.assertIn("Orm", txt)
        self.assertIn("friendly / warm", txt)
        self.assertIn("interested", txt)
        self.assertNotIn("55", txt)   # NO raw numbers!
        self.assertNotIn("35", txt)
        self.assertIn("Catholicism", txt)
        self.assertIn("Local courts here will not try adultery", txt)

    def test_incest_in_norse_county_still_secular_crime(self):
        facts = cp.evaluate_action(
            None, "ch_a", "incest",
            target_cid="ch_b",
            extra={
                "actor_dict": {"name": "Sigurd", "gender": "Male", "is_noble": False},
                "target_dict": {"name": "Astrid", "gender": "Female"},
                "own_faith_id": "rel_norse",
                "county_faith_id": "rel_norse",
                "is_close_kin": True,
            },
        )
        self.assertEqual(facts.crime_key, "incest")
        self.assertEqual(facts.forum, "secular")
        self.assertEqual(facts.court_name, "the lord's hall moot")

    def test_sunni_alcohol_forbidden_vs_zealous_catholic_allowed(self):
        sunni_txt = cp.warning_for_action(
            None, "ch_tariq", "alcohol",
            extra={
                "actor_dict": {"name": "Tariq", "visible_traits": ["Zealous"]},
                "own_faith_id": "rel_sunni",
                "county_faith_id": "rel_catholic",
            },
        )
        self.assertIn("Sunni Islam", sunni_txt)
        self.assertIn("drinking wine or strong drink a sin", sunni_txt)
        self.assertIn("Zealous", sunni_txt)

        # Zealous Catholic (non-Temperate) drinking wine -> NO warning!
        cath_txt = cp.warning_for_action(
            None, "ch_hugh", "alcohol",
            extra={
                "actor_dict": {"name": "Hugh", "visible_traits": ["Zealous", "Brave"]},
                "own_faith_id": "rel_catholic",
                "county_faith_id": "rel_catholic",
            },
        )
        self.assertEqual(cath_txt, "")

    def test_sunni_own_cowife_and_concubine_exempt(self):
        txt = cp.warning_for_action(
            None, "ch_emir", "intimacy",
            target_cid="ch_wife2",
            extra={
                "actor_dict": {"name": "Rashid", "gender": "Male", "sexuality": "Heterosexual"},
                "target_dict": {"name": "Amina", "gender": "Female"},
                "own_faith_id": "rel_sunni",
                "county_faith_id": "rel_sunni",
                "spouses": [("ch_wife1", "Fatima", 60, 30), ("ch_wife2", "Amina", 50, 40)],
            },
        )
        self.assertEqual(txt, "")

        # Own concubine
        txt_conc = cp.warning_for_action(
            None, "ch_emir", "intimacy",
            target_cid="ch_conc",
            extra={
                "actor_dict": {"name": "Rashid", "gender": "Male", "sexuality": "Heterosexual"},
                "target_dict": {"name": "Layla", "gender": "Female"},
                "own_faith_id": "rel_sunni",
                "county_faith_id": "rel_sunni",
                "bound_to_target": True,
                "spouses": [("ch_wife1", "Fatima", 60, 30)],
            },
        )
        self.assertEqual(txt_conc, "")

    def test_clerical_celibacy_catholic_bogomil_orthodox_monk_vs_orthodox_priest(self):
        # Catholic priest: celibate
        f_cath = cp.evaluate_action(
            None, "ch_pr", "tenderness", target_cid="ch_w",
            extra={
                "actor_dict": {"name": "Father Thomas", "gender": "Male", "roles": ["Priest"]},
                "target_dict": {"name": "Edith", "gender": "Female"},
                "own_faith_id": "rel_catholic",
                "county_faith_id": "rel_norse",
            },
        )
        self.assertTrue(f_cath.clerical_vow_breach)
        self.assertIn("celibacy", " ".join(f_cath.faith_sins))

        # Bogomil Perfect: celibate
        f_cathar = cp.evaluate_action(
            None, "ch_pf", "tenderness", target_cid="ch_w",
            extra={
                "actor_dict": {"name": "Brother Ivo", "gender": "Male", "roles": ["Perfect"]},
                "target_dict": {"name": "Edith", "gender": "Female"},
                "own_faith_id": "rel_cathar",
                "county_faith_id": "rel_cathar",
            },
        )
        self.assertTrue(f_cathar.clerical_vow_breach)

        # Orthodox Monk: celibate ("monastic")
        f_omonk = cp.evaluate_action(
            None, "ch_om", "tenderness", target_cid="ch_w",
            extra={
                "actor_dict": {"name": "Brother Basil", "gender": "Male", "roles": ["Monk"]},
                "target_dict": {"name": "Helena", "gender": "Female"},
                "own_faith_id": "rel_orthodox",
                "county_faith_id": "rel_orthodox",
            },
        )
        self.assertTrue(f_omonk.clerical_vow_breach)

        # Orthodox Parish Priest: NOT celibate!
        f_opriest = cp.evaluate_action(
            None, "ch_op", "tenderness", target_cid="ch_w",
            extra={
                "actor_dict": {"name": "Father Niketas", "gender": "Male", "roles": ["Priest"]},
                "target_dict": {"name": "Helena", "gender": "Female"},
                "own_faith_id": "rel_orthodox",
                "county_faith_id": "rel_orthodox",
            },
        )
        self.assertFalse(f_opriest.clerical_vow_breach)

    def test_orthodox_sunni_jewish_church_head_titles(self):
        for fid, expected_head in (
            ("rel_catholic", "Archdeacon"),
            ("rel_orthodox", "Protopresbyter"),
            ("rel_sunni", "Qadi"),
            ("rel_jewish", "Av Beth Din"),
        ):
            with self.subTest(faith=fid):
                facts = cp.evaluate_action(
                    None, "ch_a", "adultery",
                    extra={"own_faith_id": fid, "county_faith_id": fid},
                )
                self.assertIn(expected_head, facts.court_name)

    def test_slavic_sacred_hospitality_and_norse_tengri_oath_sin(self):
        f_slav = cp.evaluate_action(
            None, "ch_host", "assault", target_cid="ch_guest",
            extra={
                "actor_dict": {"name": "Bogdan", "gender": "Male"},
                "target_dict": {"name": "Marek", "gender": "Male"},
                "own_faith_id": "rel_slavic",
                "county_faith_id": "rel_slavic",
                "target_is_guest": True,
            },
        )
        self.assertTrue(any("hospitality" in s for s in f_slav.faith_sins))
        self.assertIn("guest", f_slav.target_relation)

        for fid in ("rel_norse", "rel_pagan", "rel_tengri", "rel_slavic"):
            f_oath = cp.evaluate_action(
                None, "ch_v", "treason",
                extra={"own_faith_id": fid, "county_faith_id": fid},
            )
            self.assertTrue(any("oath" in s or "betrayal" in s for s in f_oath.faith_sins), fid)

    def test_secret_cathar_and_atheist_heresy_commoner_vs_noble(self):
        # Commoner secret Atheist in Catholic county -> burning at the stake
        f_comm = cp.evaluate_action(
            None, "ch_ath", "heresy",
            extra={
                "actor_dict": {"name": "Giles", "is_noble": False},
                "own_faith_id": "rel_catholic",
                "secret_faith_id": "rel_atheism",
                "county_faith_id": "rel_catholic",
            },
        )
        self.assertTrue(f_comm.secret_faith_exposure)
        self.assertIn("burning at the stake", " ".join(f_comm.legal_consequences))

        # Noble secret Cathar in Catholic county -> excommunication, NOT burned!
        f_nob = cp.evaluate_action(
            None, "ch_cat", "heresy",
            extra={
                "actor_dict": {"name": "Lord Guy", "is_noble": True},
                "own_faith_id": "rel_catholic",
                "secret_faith_id": "rel_cathar",
                "county_faith_id": "rel_catholic",
            },
        )
        self.assertTrue(f_nob.secret_faith_exposure)
        self.assertIn("excommunication", " ".join(f_nob.legal_consequences))
        self.assertNotIn("stake", " ".join(f_nob.legal_consequences))

    def test_church_court_muted_and_apostasy_not_heard(self):
        # Muted church court (faith_policy.church_court_sits=False)
        f_muted = cp.evaluate_action(
            None, "ch_a", "adultery",
            extra={
                "own_faith_id": "rel_catholic",
                "county_faith_id": "rel_catholic",
                "church_court_active": False,
            },
        )
        self.assertEqual(f_muted.crime_key, "")
        self.assertEqual(f_muted.local_exempt_wrong, "adultery")

        # Apostasy not heard (faith_policy.apostasy_heard=False)
        f_ap = cp.evaluate_action(
            None, "ch_a", "apostasy",
            extra={
                "own_faith_id": "rel_catholic",
                "county_faith_id": "rel_catholic",
                "church_court_active": True,
                "apostasy_heard": False,
            },
        )
        self.assertEqual(f_ap.crime_key, "")
        self.assertEqual(f_ap.local_exempt_wrong, "changing your faith")


# ---------------------------------------------------------------------------
# 4. Sexuality, Traits, Values, never_would, Station & Exemptions
# ---------------------------------------------------------------------------

class TestPersonalFactorsStationAndExemptions(unittest.TestCase):
    def test_sexuality_mismatches_all_variants(self):
        cases = [
            ("Heterosexual", "Male", "Male", "drawn to women, not men"),
            ("Heterosexual", "Female", "Female", "drawn to men, not women"),
            ("Homosexual", "Male", "Female", "drawn to men, not women"),
            ("Homosexual", "Female", "Male", "drawn to women, not men"),
            ("Asexual", "Female", "Male", "no sexual desire"),
            ("Asexual / Undeveloped", "Male", "Female", "no sexual desire"),
        ]
        for sx, ag, tg, expected in cases:
            with self.subTest(sx=sx, ag=ag, tg=tg):
                facts = cp.evaluate_action(
                    None, "ch_a", "intimacy", target_cid="ch_b",
                    extra={
                        "actor_dict": {"gender": ag, "sexuality": sx},
                        "target_dict": {"gender": tg},
                        "own_faith_id": "rel_norse",
                        "county_faith_id": "rel_norse",
                    },
                )
                self.assertIn(expected, facts.orientation_conflict)

        # Bisexual -> no conflict
        f_bi = cp.evaluate_action(
            None, "ch_a", "intimacy", target_cid="ch_b",
            extra={
                "actor_dict": {"gender": "Female", "sexuality": "Bisexual"},
                "target_dict": {"gender": "Female"},
                "own_faith_id": "rel_matriarchal",
                "county_faith_id": "rel_matriarchal",
            },
        )
        self.assertEqual(f_bi.orientation_conflict, "")

    def test_traits_never_hallucinated_and_values_shortfall_and_never_would(self):
        # Callous / Deceitful / Lustful soul committing theft — MUST NOT cite Honest/Just/Chaste!
        f_rogue = cp.evaluate_action(
            None, "ch_rogue", "theft",
            extra={
                "actor_dict": {
                    "name": "Wat",
                    "visible_traits": ["Deceitful", "Greedy", "Callous"],
                    "values": ["Honest"],  # shortfall: admires Honest despite being Deceitful!
                    "soul": '{"never_would": "I would never steal from a poor widow"}',
                },
                "county_faith_id": "rel_catholic",
            },
        )
        self.assertEqual(f_rogue.conflicting_traits, ())
        self.assertEqual(f_rogue.conflicting_values, ("Honest",))
        self.assertIn("steal from a poor widow", f_rogue.never_would_match)
        txt = cp.render_warning(f_rogue)
        self.assertIn("you hold Honest dear", txt)
        self.assertIn("steal from a poor widow", txt)

        # Irrelevant never_would MUST NOT fire on unrelated action
        f_unrel = cp.evaluate_action(
            None, "ch_rogue", "fornication",
            extra={
                "actor_dict": {
                    "name": "Wat",
                    "soul": '{"never_would": "I would never steal from a poor widow"}',
                },
                "county_faith_id": "rel_catholic",
            },
        )
        self.assertEqual(f_unrel.never_would_match, "")

    def test_station_punishments_noble_vs_commoner_and_third_felony(self):
        # Commoner with 2 prior convictions committing theft -> hall moot, stocks, flogging, branding, rope!
        f_comm = cp.evaluate_action(
            None, "ch_c", "theft",
            witness_names=["Hilda", "Walter"],
            extra={
                "actor_dict": {"name": "Dick", "is_noble": False, "oft_guilty": 2},
                "county_faith_id": "rel_catholic",
            },
        )
        self.assertEqual(f_comm.court_name, "the lord's hall moot")
        cons_c = " ".join(f_comm.legal_consequences)
        self.assertIn("stocks", cons_c)
        self.assertIn("flogging", cons_c)
        self.assertIn("branding", cons_c)
        self.assertIn("rope", cons_c)
        txt_c = cp.render_warning(f_comm)
        self.assertIn("Hilda and Walter", txt_c)

        # Noble with same crime -> shire court, NO corporal punishments!
        f_nob = cp.evaluate_action(
            None, "ch_n", "theft",
            extra={
                "actor_dict": {"name": "Lord Hugh", "is_noble": True, "oft_guilty": 0},
                "county_faith_id": "rel_catholic",
            },
        )
        self.assertEqual(f_nob.court_name, "the shire court")
        cons_n = " ".join(f_nob.legal_consequences)
        self.assertNotIn("stocks", cons_n)
        self.assertNotIn("flogging", cons_n)
        self.assertNotIn("branding", cons_n)

        # Murder wergild scales by victim station (ceorl £10 vs thegn £60)
        f_m_ceorl = cp.evaluate_action(
            None, "ch_n", "murder", target_cid="ch_v1",
            extra={"actor_dict": {"is_noble": True}, "target_dict": {"is_noble": False}},
        )
        f_m_thegn = cp.evaluate_action(
            None, "ch_n", "murder", target_cid="ch_v2",
            extra={"actor_dict": {"is_noble": True}, "target_dict": {"is_noble": True}},
        )
        self.assertIn("£10", " ".join(f_m_ceorl.legal_consequences))
        self.assertIn("£60", " ".join(f_m_thegn.legal_consequences))

    def test_lawful_exemptions_and_non_crime_taboos(self):
        # Killing an outlaw -> lawful exemption -> ""
        self.assertEqual(cp.warning_for_action(
            None, "ch_a", "murder", target_cid="ch_out",
            extra={"target_dict": {"name": "Wolf", "outlawed": True}},
        ), "")
        # Lawful duel -> ""
        self.assertEqual(cp.warning_for_action(
            None, "ch_a", "assault", target_cid="ch_foe",
            extra={"lawful_duel": True},
        ), "")
        # Striking a yielded foe in a duel -> NOT exempt!
        self.assertTrue(cp.warning_for_action(
            None, "ch_a", "struck_yielding", target_cid="ch_foe",
            extra={"lawful_duel": True, "struck_yielding": True},
        ))
        # Undressing alone in private -> "", in public -> warns!
        self.assertEqual(cp.warning_for_action(None, "ch_a", "public_nudity", room_is_public=False), "")
        self.assertIn("scandal", cp.warning_for_action(
            None, "ch_a", "public_nudity", room_is_public=True, witness_names=["Edith"],
        ))
        # Norse human sacrifice permitted, Catholic forbidden
        self.assertEqual(cp.warning_for_action(
            None, "ch_n", "prisoner_sacrificed", extra={"own_faith_id": "rel_norse"},
        ), "")
        self.assertIn("human sacrifice a sin", cp.warning_for_action(
            None, "ch_c", "prisoner_sacrificed", extra={"own_faith_id": "rel_catholic"},
        ))
        # All other non-crime taboos produce clear warnings
        for taboo in (
            "self_pleasure", "usury", "church_seized", "clerical_vow_breach",
            "oath_breaking", "hospitality_breach", "unjust_arrest", "unlawful_search",
            "torture", "espionage", "willing_bite_exposure", "bastardy_finish",
        ):
            with self.subTest(taboo=taboo):
                out = cp.warning_for_action(
                    None, "ch_a", taboo,
                    witness_names=["Bystander"],
                    room_is_public=True,
                    extra={
                        "actor_dict": {"visible_traits": ["Chaste", "Just", "Compassionate", "Honest", "Loyal", "Generous", "Zealous"]},
                        "own_faith_id": "rel_catholic",
                        "county_faith_id": "rel_catholic",
                        "clerical_celibate": (taboo == "clerical_vow_breach"),
                    },
                )
                self.assertTrue(out, f"Non-crime taboo {taboo} produced empty warning")


# ---------------------------------------------------------------------------
# 5. FakeConn DB-layer & Handshake `dialogue_tail_warning` tests
# ---------------------------------------------------------------------------

class TestFakeConnAndDialogueTailWarning(unittest.TestCase):
    def _build_world(self):
        conn = FakeConn()
        conn.add_loc("county_1", "County", "Kent")
        conn.add_loc("keep_1", "Fortification", "Larkhold", parent="county_1")
        conn.add_loc("room_hall", "Room", "Great Hall", parent="keep_1")
        conn.set_county_faith("county_1", "rel_catholic")

        conn.add_char(
            "ch_ymma", name="Ymma", gender="Female", sexuality="Heterosexual",
            is_noble=False, visible_traits=["Chaste", "Honest"],
            soul='{"never_would": "I would never betray my husband"}',
        )
        conn.add_char("ch_orm", name="Orm", gender="Male", sexuality="Heterosexual")
        conn.add_char("ch_lord", name="Lord Aldric", gender="Male", sexuality="Heterosexual", is_noble=True)
        conn.add_char("ch_judith", name="Lady Judith", gender="Female", sexuality="Bisexual", is_noble=True)

        conn.edges["FOLLOWS_RELIGION"].extend([
            ("ch_ymma", "rel_catholic"),
            ("ch_orm", "rel_catholic"),
            ("ch_lord", "rel_catholic"),
            ("ch_judith", "rel_matriarchal"),
        ])
        conn.edges["LOCATED_IN"].extend([
            ("ch_ymma", "room_hall"),
            ("ch_orm", "room_hall"),
            ("ch_lord", "room_hall"),
            ("ch_judith", "room_hall"),
        ])
        conn.edges["MARRIED_TO"].append(("ch_ymma", "ch_orm"))
        conn.edges["OPINION_OF"].append(("ch_ymma", "ch_orm", 70))
        conn.edges["ATTRACTION_TO"].append(("ch_ymma", "ch_orm", 30))
        conn.edges["OPINION_OF"].append(("ch_ymma", "ch_lord", 50))
        conn.edges["TRUST_OF"].append(("ch_ymma", "ch_lord", 40))
        return conn

    def test_peaceful_turn_and_outcome_directive_are_silent(self):
        conn = self._build_world()
        # No ask on table -> ""
        self.assertEqual(cp.dialogue_tail_warning(
            conn, actor_cid="ch_ymma", npc=conn.chars["ch_ymma"],
            place_id="room_hall", witness_names=["Hilda"],
        ), "")
        # outcome_directive already decided -> "" even with reach_ask!
        self.assertEqual(cp.dialogue_tail_warning(
            conn, actor_cid="ch_ymma", npc=conn.chars["ch_ymma"],
            reach_ask={"verb": "be_intimate", "actor_cid": "ch_lord", "actor_name": "Lord Aldric"},
            place_id="room_hall", outcome_directive="She yields to his persuasion.",
        ), "")

    def test_reach_ask_reads_spouse_opinion_faith_law_and_witnesses_from_conn(self):
        conn = self._build_world()
        txt = cp.dialogue_tail_warning(
            conn,
            actor_cid="ch_ymma",
            npc=conn.chars["ch_ymma"],
            all_chars=list(conn.chars.values()),
            reach_ask={"verb": "be_intimate", "actor_cid": "ch_lord", "actor_name": "Lord Aldric"},
            place_id="room_hall",
            witness_names=["Hilda", "Walter"],
            room_is_public=True,
        )
        self.assertIn("Orm", txt)
        self.assertIn("friendly / warm", txt)
        self.assertIn("interested", txt)
        self.assertIn("Chaste", txt)
        self.assertIn("betray your husband", txt)
        self.assertIn("Catholicism", txt)
        self.assertIn("Archdeacon's church court", txt)
        self.assertIn("Hilda and Walter", txt)

        # Own spouse asking in private -> ""
        self.assertEqual(cp.dialogue_tail_warning(
            conn,
            actor_cid="ch_ymma",
            npc=conn.chars["ch_ymma"],
            all_chars=list(conn.chars.values()),
            reach_ask={"verb": "be_intimate", "actor_cid": "ch_orm", "actor_name": "Orm"},
            place_id="room_hall",
            room_is_public=False,
        ), "")

        # Friendly hug -> ""
        self.assertEqual(cp.dialogue_tail_warning(
            conn,
            actor_cid="ch_ymma",
            npc=conn.chars["ch_ymma"],
            reach_ask={"verb": "hug", "actor_cid": "ch_lord", "actor_name": "Lord Aldric"},
            place_id="room_hall",
        ), "")

        # Reach ask meant for another NPC -> ""
        self.assertEqual(cp.dialogue_tail_warning(
            conn,
            actor_cid="ch_ymma",
            npc=conn.chars["ch_ymma"],
            reach_ask={"verb": "be_intimate", "actor_cid": "ch_lord", "to": "ch_judith"},
            place_id="room_hall",
        ), "")

    def test_parley_plot_ask_and_answer_plot_and_whisper_vs_earshot(self):
        conn = self._build_world()
        plot = {"id": "p1", "kind": "kill", "aim": "poison", "target_id": "ch_lord", "secrecy": 80}
        txt_loud = cp.dialogue_tail_warning(
            conn,
            actor_cid="ch_ymma",
            npc=conn.chars["ch_ymma"],
            all_chars=list(conn.chars.values()),
            parley_plot_ask={"to": "ch_ymma", "plot": plot, "job": "food", "whispered": False},
            place_id="room_hall",
            witness_names=["Guard Hal"],
        )
        self.assertIn("Lord Aldric", txt_loud)
        self.assertIn("friendly / warm", txt_loud)
        self.assertIn("poisoning", txt_loud)
        self.assertIn("treason", txt_loud)
        self.assertIn("Guard Hal", txt_loud)

        # Whispered -> bystanders NOT listed
        txt_whisp = cp.dialogue_tail_warning(
            conn,
            actor_cid="ch_ymma",
            npc=conn.chars["ch_ymma"],
            all_chars=list(conn.chars.values()),
            parley_plot_ask={"to": "ch_ymma", "plot": plot, "job": "food", "whispered": True},
            place_id="room_hall",
            witness_names=["Guard Hal"],
        )
        self.assertNotIn("Guard Hal", txt_whisp)

        # Addressed to someone else -> ""
        self.assertEqual(cp.dialogue_tail_warning(
            conn, actor_cid="ch_ymma", npc=conn.chars["ch_ymma"],
            parley_plot_ask={"to": "ch_judith", "plot": plot},
            place_id="room_hall",
        ), "")

        # NPC->NPC menu["answer_plot"] via sess.recruit_ctx
        sess = types.SimpleNamespace(recruit_ctx={"plot": plot, "asked_id": "ch_ymma"})
        txt_npc = cp.dialogue_tail_warning(
            conn, actor_cid="ch_ymma", npc=conn.chars["ch_ymma"],
            all_chars=list(conn.chars.values()),
            menu={"answer_plot": {"asker": "Lady Judith"}},
            sess=sess, place_id="room_hall",
        )
        self.assertIn("poisoning", txt_npc)

    def test_blackmail_testimony_put_to_finish_and_orders(self):
        conn = self._build_world()

        # Blackmail demand (comply possible vs impossible)
        bm_txt = cp.dialogue_tail_warning(
            conn, actor_cid="ch_ymma", npc=conn.chars["ch_ymma"],
            menu={"blackmail_put": {
                "id": "bm_1", "from_cid": "ch_judith", "from_name": "Lady Judith",
                "demand_kind": "silence", "can_comply": True, "extort_n": 2,
            }},
            place_id="room_hall",
        )
        self.assertIn("complicit", bm_txt)
        self.assertIn("Honest", bm_txt)
        self.assertEqual(cp.dialogue_tail_warning(
            conn, actor_cid="ch_ymma", npc=conn.chars["ch_ymma"],
            menu={"blackmail_put": {"id": "bm_1", "can_comply": False}},
            place_id="room_hall",
        ), "")

        # Testimony: honest witness (no cover/confess/tell line) -> ""
        self.assertEqual(cp.dialogue_tail_warning(
            conn, actor_cid="ch_ymma", npc=conn.chars["ch_ymma"],
            menu={"testimony": {"options": [{"id": "at", "kind": "at"}, {"id": "refuse", "kind": "refuse"}], "block": ""}},
            place_id="room_hall",
        ), "")
        # Testimony: cover option at moot -> warns perjury!
        ty_txt = cp.dialogue_tail_warning(
            conn, actor_cid="ch_ymma", npc=conn.chars["ch_ymma"],
            menu={"testimony": {
                "options": [{"id": "cover1", "kind": "cover"}, {"id": "deny", "kind": "deny"}],
                "block": ddx.DYN_TESTIFY_AT_MOOT + "\n" + ddx.DYN_TESTIFY_TELL_POORLY,
            }},
            place_id="room_hall",
        )
        self.assertIn("perjury", ty_txt)
        self.assertIn("Honest", ty_txt)

        # put_to: guilty -> non-crime false_denial (NOT court perjury); innocent -> ""
        pt_txt = cp.dialogue_tail_warning(
            conn, actor_cid="ch_ymma", npc=conn.chars["ch_ymma"],
            menu={"put_to": {"id": "d1", "true": True}}, place_id="room_hall",
        )
        self.assertIn("not perjury", pt_txt)
        self.assertNotIn("hall moot", pt_txt)
        self.assertEqual(cp.dialogue_tail_warning(
            conn, actor_cid="ch_ymma", npc=conn.chars["ch_ymma"],
            menu={"put_to": {"id": "d1", "true": False}}, place_id="room_hall",
        ), "")

        # fade_finish_open: unwed partner -> warns bastardy; lawful spouse -> ""
        self.assertIn("out of wedlock", cp.dialogue_tail_warning(
            conn, actor_cid="ch_ymma", npc=conn.chars["ch_ymma"],
            all_chars=list(conn.chars.values()),
            menu={"fade_finish_open": True, "pose": {"partners": ["ch_ymma", "ch_lord"]}},
            place_id="room_hall",
        ))
        self.assertEqual(cp.dialogue_tail_warning(
            conn, actor_cid="ch_ymma", npc=conn.chars["ch_ymma"],
            all_chars=list(conn.chars.values()),
            menu={"fade_finish_open": True, "pose": {"partners": ["ch_ymma", "ch_orm"]}},
            place_id="room_hall",
        ), "")

        # order_proposal: routine fetch -> ""; unlawful arrest -> warns!
        self.assertEqual(cp.dialogue_tail_warning(
            conn, actor_cid="ch_ymma", npc=conn.chars["ch_ymma"],
            order_proposal={"do": "fetch", "who_name": "Orm"},
            place_id="room_hall",
        ), "")
        self.assertIn("tyranny", cp.dialogue_tail_warning(
            conn, actor_cid="ch_ymma", npc=conn.chars["ch_ymma"],
            order_proposal={"do": "unjust_arrest", "who_name": "Orm"},
            place_id="room_hall",
        ))

    def test_all_ddx_conscience_templates_rendered(self):
        """Ensure every single DYN_CONSCIENCE_* template is actually exercised."""
        slot_re = re.compile(r"\{([A-Za-z_][A-Za-z0-9_]*)\}")
        outputs = [
            cp.render_warning(cp.ConscienceFacts(
                action_kind="intimacy", action_label="being intimate with Judith",
                target_name="Judith", target_relation="your close kin", target_feel="friendly / warm",
                orientation_conflict="you are drawn to men, not women",
                spouse_bonds=(("Orm", "friendly / warm", "an affair scars the marriage"),),
                lover_bonds=(("Wulf", "slightly friendly"),),
                own_faith_name="Catholicism", faith_sins=("adultery",),
                conflicting_traits=("Chaste",), never_would_match="betray your marriage",
                crime_key="adultery", crime_word="adultery",
                court_name="the Archdeacon's church court", legal_consequences=("10s penance",),
                witness_names=("Hilda",),
            )),
            cp.render_warning(cp.ConscienceFacts(
                action_kind="intimacy", action_label="being intimate with Judith",
                own_faith_name="Sisters of the Moon", faith_exempt_note="love between two of one sex",
                local_exempt_wrong="adultery", room_is_public=True,
            )),
            cp.render_warning(cp.ConscienceFacts(
                action_kind="usury", action_label="lending at interest",
                non_crime_notes=("lending at interest marks you a usurer",),
                witness_names=("Hilda",),
            )),
            cp.render_warning(cp.ConscienceFacts(
                action_kind="public_nudity", action_label="public nudity",
                non_crime_notes=("stripping bare in company brings open scandal",),
                room_is_public=True,
            )),
        ]
        blob = "\n".join(outputs)
        for entry in ddx.EXT_REGISTRY:
            if not entry["const"].startswith("DYN_CONSCIENCE_"):
                continue
            text = getattr(ddx, entry["const"])
            runs = [r for r in slot_re.split(text)[::2] if r.strip()]
            longest = max(runs, key=len) if runs else ""
            self.assertIn(longest, blob, f"Template {entry['const']} was not rendered")


# ---------------------------------------------------------------------------
# 6. FEAR_OF (requester / spouse / target) & Verifier #13 Regression Tests
# ---------------------------------------------------------------------------

class TestFearOfAndVerifier13Regressions(unittest.TestCase):
    def _build_conn(self):
        conn = FakeConn()
        conn.add_loc("county_1", "County", "Kent")
        conn.add_loc("keep_1", "Fortification", "Larkhold", parent="county_1")
        conn.add_loc("room_hall", "Room", "Great Hall", parent="keep_1")
        conn.set_county_faith("county_1", "rel_catholic")
        conn.add_char("ch_ymma", name="Ymma", gender="Female", sexuality="Heterosexual",
                      is_noble=False, visible_traits=["Chaste", "Honest", "Loyal", "Zealous"],
                      soul='{"never_would": "I would never touch close kin or betray my husband"}')
        conn.add_char("ch_orm", name="Orm", gender="Male", sexuality="Heterosexual")
        conn.add_char("ch_lord", name="Lord Aldric", gender="Male", sexuality="Heterosexual", is_noble=True)
        conn.add_char("ch_judith", name="Lady Judith", gender="Female", sexuality="Bisexual", is_noble=True)
        conn.add_char("ch_child", name="Pip", gender="Male", sexuality="Heterosexual", dob=None)
        conn.edges["FOLLOWS_RELIGION"].extend([
            ("ch_ymma", "rel_catholic"), ("ch_orm", "rel_catholic"),
            ("ch_lord", "rel_catholic"), ("ch_judith", "rel_matriarchal"),
        ])
        conn.edges["LOCATED_IN"].extend([("ch_ymma", "room_hall"), ("ch_orm", "room_hall"), ("ch_lord", "room_hall")])
        conn.edges["MARRIED_TO"].append(("ch_ymma", "ch_orm"))
        return conn

    def test_fear_of_requester_spouse_and_target_in_words_only(self):
        conn = self._build_conn()
        # Intimidated by spouse Orm (35), terrified of requester Lady Judith (75), intimidated by target Lord Aldric (40)
        conn.edges["FEAR_OF"].extend([
            ("ch_ymma", "ch_orm", 35),
            ("ch_ymma", "ch_judith", 75),
            ("ch_ymma", "ch_lord", 40),
        ])
        # 1. Reach ask intimacy from feared Lord Aldric while fearing spouse Orm
        t_int = cp.dialogue_tail_warning(
            conn, actor_cid="ch_ymma", npc=conn.chars["ch_ymma"], all_chars=list(conn.chars.values()),
            reach_ask={"verb": "be_intimate", "actor_cid": "ch_lord", "actor_name": "Lord Aldric"},
            place_id="room_hall",
        )
        self.assertIn("intimidated by Orm", t_int)
        self.assertIn("intimidated by Lord Aldric, so refusing carries danger too", t_int)
        for num in ("35", "40", "75"):
            self.assertNotIn(num, t_int)

        # 2. Plot ask from terrified-of Lady Judith targeting intimidated-by Lord Aldric
        plot = {"id": "p1", "kind": "kill", "aim": "poison", "target_id": "ch_lord", "secrecy": 80}
        t_plot = cp.dialogue_tail_warning(
            conn, actor_cid="ch_ymma", npc=conn.chars["ch_ymma"], all_chars=list(conn.chars.values()),
            parley_plot_ask={"to": "ch_ymma", "from": "ch_judith", "plot": plot, "job": "food"},
            place_id="room_hall",
        )
        self.assertIn("terrified of Lady Judith, so refusing carries danger too", t_plot)
        self.assertIn("Toward Lord Aldric: intimidated", t_plot)
        self.assertNotIn("75", t_plot)
        self.assertNotIn("40", t_plot)

        # 3. Blackmail put from feared Lady Judith + order proposal from feared Lord Aldric
        t_bm = cp.dialogue_tail_warning(
            conn, actor_cid="ch_ymma", npc=conn.chars["ch_ymma"], all_chars=list(conn.chars.values()),
            menu={"blackmail_put": {"id": "bm1", "from_cid": "ch_judith", "from_name": "Lady Judith", "demand_kind": "silence", "can_comply": True}},
            place_id="room_hall",
        )
        self.assertIn("terrified of Lady Judith, so refusing carries danger too", t_bm)

        # 4. Below FEAR_NOTABLE (<20) -> zero fear wording
        conn2 = self._build_conn()
        conn2.edges["FEAR_OF"].extend([("ch_ymma", "ch_orm", 15), ("ch_ymma", "ch_lord", -50)])
        t_calm = cp.dialogue_tail_warning(
            conn2, actor_cid="ch_ymma", npc=conn2.chars["ch_ymma"], all_chars=list(conn2.chars.values()),
            reach_ask={"verb": "be_intimate", "actor_cid": "ch_lord", "actor_name": "Lord Aldric"},
            place_id="room_hall",
        )
        self.assertNotIn("intimidated", t_calm)
        self.assertNotIn("terrified", t_calm)
        self.assertNotIn("refusing carries danger", t_calm)

    def test_verifier13_bug1_faith_sin_grammar_all_branches(self):
        cases = [
            ("rel_norse", "treason", {}),
            ("rel_catholic", "child_wrong", {}),
            ("rel_catholic", "adultery", {"clerical_celibate": True}),
            ("rel_catholic", "prisoner_sacrificed", {}),
            ("rel_catholic", "bite", {}),
            ("rel_sunni", "alcohol", {}),
            ("rel_cathar", "murder", {}),
            ("rel_cathar", "alcohol", {}),
            ("rel_slavic", "hospitality_breach", {}),
            ("rel_jewish", "perjury", {}),
            ("rel_matriarchal", "torture", {}),
            ("rel_atheism", "heresy", {"county_faith_id": "rel_catholic"}),
            ("rel_atheism", "heresy", {"county_faith_id": "rel_norse"}),
        ]
        for fid, act, extra in cases:
            with self.subTest(faith=fid, action=act):
                ex = {"own_faith_id": fid, "county_faith_id": fid, **extra}
                txt = cp.warning_for_action(None, "ch_a", act, extra=ex)
                self.assertTrue(txt)
                self.assertNotIn("is a sin is a sin", txt)
                self.assertNotIn("abomination is a sin", txt)
                self.assertNotIn("Atheism counts", txt)
                self.assertNotIn("intimidated of", txt)

    def test_verifier13_bug2_and_bug3_testimony_moot_vs_private_and_cracked_doer(self):
        conn = self._build_conn()
        # Private inquiry testimony (at_moot=False) -> non-crime private_falsehood, NO court/fine!
        f_priv = cp.dialogue_tail_warning(
            conn, actor_cid="ch_ymma", npc=conn.chars["ch_ymma"],
            menu={"testimony": {"options": [{"id": "cov", "kind": "cover"}], "block": ddx.DYN_TESTIFY_TELL_POORLY, "at_moot": False}},
            place_id="room_hall",
        )
        self.assertIn("not court perjury", f_priv)
        self.assertNotIn("hall moot", f_priv)
        # Formal moot testimony (at_moot=True) -> formal perjury with court & fines!
        f_moot = cp.dialogue_tail_warning(
            conn, actor_cid="ch_ymma", npc=conn.chars["ch_ymma"],
            menu={"testimony": {"options": [{"id": "cov", "kind": "cover"}], "block": ddx.DYN_TESTIFY_AT_MOOT + "\n" + ddx.DYN_TESTIFY_TELL_WELL}},
            place_id="room_hall",
        )
        self.assertIn("perjury", f_moot)
        self.assertIn("hall moot", f_moot)
        # Bug #3: Cracked doer (confess only, no deny/dont_know/cover, no tell line) -> silent ""!
        self.assertEqual(cp.dialogue_tail_warning(
            conn, actor_cid="ch_ymma", npc=conn.chars["ch_ymma"],
            menu={"testimony": {"options": [{"id": "confess", "kind": "confess"}, {"id": "at", "kind": "at"}], "block": ddx.DYN_TESTIFY_AT_MOOT}},
            place_id="room_hall",
        ), "")
        # Uncracked doer (confess + deny) -> warns!
        self.assertIn("perjury", cp.dialogue_tail_warning(
            conn, actor_cid="ch_ymma", npc=conn.chars["ch_ymma"],
            menu={"testimony": {"options": [{"id": "confess", "kind": "confess"}, {"id": "deny", "kind": "deny"}], "block": ddx.DYN_TESTIFY_AT_MOOT}},
            place_id="room_hall",
        ))

    def test_verifier13_bug4_reach_ask_loan_kind_and_market_warden_guard(self):
        from db import loan_in_person as lip
        conn = self._build_conn()
        orig_options = lip.options
        try:
            # Moneylender without rate_pct in reach_ask -> warns usury!
            lip.options = lambda _c, _oc, _ac: {"ok": True, "kind": "moneylender", "rate_pct": 3.0}
            txt_ml = cp.dialogue_tail_warning(
                conn, actor_cid="ch_ymma", npc=conn.chars["ch_ymma"],
                reach_ask={"verb": "loan", "actor_cid": "ch_lord", "amount": 1500},
                place_id="room_hall",
            )
            self.assertIn("usurer", txt_ml)
            self.assertIn("pilgrimage", txt_ml)

            # Burgess (Market Warden) even WITH rate_pct=1.5 from main.py -> silent ""!
            lip.options = lambda _c, _oc, _ac: {"ok": True, "kind": "burgess", "rate_pct": 1.5}
            self.assertEqual(cp.dialogue_tail_warning(
                conn, actor_cid="ch_ymma", npc=conn.chars["ch_ymma"],
                reach_ask={"verb": "loan", "actor_cid": "ch_lord", "amount": 1500, "rate_pct": 1.5},
                place_id="room_hall",
            ), "")

            # Blocked loan (rate_pct=0 from main.py when not can_lend) -> silent ""!
            lip.options = lambda _c, _oc, _ac: {"ok": False, "kind": "moneylender", "rate_pct": 3.0}
            self.assertEqual(cp.dialogue_tail_warning(
                conn, actor_cid="ch_ymma", npc=conn.chars["ch_ymma"],
                reach_ask={"verb": "loan", "actor_cid": "ch_lord", "amount": 1500, "rate_pct": 0},
                place_id="room_hall",
            ), "")
        finally:
            lip.options = orig_options

    def test_verifier13_bug5_bug6_bug7_bug8_bug9(self):
        conn = self._build_conn()
        # Bug #5: reach_ask be_intimate (kind="intimacy") resolves adultery -> catches Zealous & Honest,
        # and close-kin intimacy resolves incest -> catches "kin" never_would!
        t_int = cp.dialogue_tail_warning(
            conn, actor_cid="ch_ymma", npc=conn.chars["ch_ymma"], all_chars=list(conn.chars.values()),
            reach_ask={"verb": "be_intimate", "actor_cid": "ch_lord", "actor_name": "Lord Aldric"},
            place_id="room_hall",
        )
        self.assertIn("Zealous", t_int)
        self.assertIn("Honest", t_int)
        f_inc = cp.evaluate_action(
            None, "ch_ymma", "intimacy", target_cid="ch_lord",
            extra={"actor_dict": conn.chars["ch_ymma"], "target_dict": conn.chars["ch_lord"], "is_close_kin": True, "county_faith_id": "rel_catholic"},
        )
        self.assertEqual(f_inc.crime_key, "incest")
        self.assertIn("close kin", f_inc.never_would_match)

        # Bug #6: Married Sister of the Moon in Catholic county -> adultery, NO "holds no sin" faith_exempt_note!
        f_ms = cp.evaluate_action(
            None, "ch_judith", "intimacy", target_cid="ch_ymma",
            extra={
                "actor_dict": {"name": "Lady Judith", "gender": "Female", "sexuality": "Bisexual"},
                "target_dict": {"name": "Ymma", "gender": "Female"},
                "spouses": [("ch_h", "Hugh", 50, 20)],
                "own_faith_id": "rel_matriarchal", "county_faith_id": "rel_catholic",
            },
        )
        self.assertEqual(f_ms.crime_key, "adultery")
        self.assertEqual(f_ms.faith_exempt_note, "")
        self.assertNotIn("holds no sin", cp.render_warning(f_ms))

        # Bug #7: blackmail_put with demand_kind="tell" -> Honest/Loyal + secret-betrayal note!
        t_tell = cp.dialogue_tail_warning(
            conn, actor_cid="ch_ymma", npc=conn.chars["ch_ymma"],
            menu={"blackmail_put": {"id": "bm2", "from_cid": "ch_judith", "from_name": "Lady Judith", "demand_kind": "tell", "can_comply": True}},
            place_id="room_hall",
        )
        self.assertIn("betraying another's secret", t_tell)
        self.assertIn("Honest", t_tell)
        self.assertIn("Loyal", t_tell)

        # Bug #8: Split lazy oft_guilty/outlawed query failing on fresh DB does NOT drop base Character profile!
        conn.fail_lazy_justice_cols = True
        f_lazy = cp.evaluate_action(conn, "ch_ymma", "theft", place_id="room_hall")
        self.assertIn("Honest", f_lazy.conflicting_traits)
        self.assertEqual(f_lazy.crime_key, "theft")
        conn.fail_lazy_justice_cols = False

        # Bug #9: lie_beside with minor -> child_wrong; fade_finish_open falls back to offer_to_me["from"]!
        f_lb = cp.evaluate_action(
            None, "ch_lord", "lie_beside", target_cid="ch_child",
            extra={"actor_dict": {"name": "Lord Aldric", "gender": "Male", "age": 30},
                   "target_dict": {"name": "Pip", "gender": "Male", "age": 10}, "county_faith_id": "rel_catholic"},
        )
        self.assertEqual(f_lb.crime_key, "child_wrong")
        t_ff = cp.dialogue_tail_warning(
            conn, actor_cid="ch_ymma", npc=conn.chars["ch_ymma"], all_chars=list(conn.chars.values()),
            menu={"fade_finish_open": True, "pose": {}, "offer_to_me": {"from": "ch_lord"}},
            place_id="room_hall",
        )
        self.assertIn("finishing inside Lord Aldric", t_ff)
        self.assertIn("out of wedlock", t_ff)


if __name__ == "__main__":
    unittest.main(verbosity=2)
