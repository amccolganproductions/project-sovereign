"""
Prompt-editor save probe - the editor's core is safe and generic.

THE LAW THIS PINS
-----------------
Saving a prompt tab rewrites ONE constant's span in the author's file and nothing
else: slice by character index (the files carry em dashes; ast columns are UTF-8
bytes), keep the file's own newline style (CRLF stays CRLF), re-read the file at
every save (two tabs of one file back to back never clobber each other). Only a
changed tab is written. A changed leading/trailing whitespace, a dropped or added
declared {slot}, a read-only tab and a constant built from other names are all
REFUSED with a plain message - never a silent success. The preview's fake client
writes nothing to the DB (soul.ensure_soul / ensure_values).

No world needed: this probe copies a real prompt module to a temp dir and never
opens Kuzu.
"""
import ast
import importlib
import os
import re
import shutil
import sys
import tempfile
import types

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
os.environ.setdefault("SOVEREIGN_NO_LLM", "1")

import prompt_catalog as pc  # noqa: E402

BACKEND = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
PASSED, FAILED = [], []


def check(name, cond):
    (PASSED if cond else FAILED).append(name)
    print(("PASS " if cond else "FAIL ") + name)


def consts(path):
    """{name: value} of every module-level string-literal constant in a file."""
    out = {}
    with open(path, encoding="utf-8", newline="") as f:
        tree = ast.parse(f.read())
    for n in tree.body:
        if isinstance(n, ast.Assign) and len(n.targets) == 1 \
                and isinstance(n.targets[0], ast.Name):
            try:
                v = ast.literal_eval(n.value)
            except Exception:
                continue
            if isinstance(v, str):
                out[n.targets[0].id] = v
    return out


tmp = tempfile.mkdtemp(prefix="promptsave_")
try:
    # ---- 1. a real prompt module, non-ASCII text, CRLF endings ---------------
    src_real = os.path.join(BACKEND, "dialogue_prompts.py")
    with open(src_real, encoding="utf-8", newline="") as f:
        text = f.read()
    check("fixture has non-ASCII text (em dashes)", any(ord(c) > 127 for c in text))
    crlf = text.replace("\r\n", "\n").replace("\n", "\r\n")
    path = os.path.join(tmp, "tmp_prompts_crlf.py")
    with open(path, "w", encoding="utf-8", newline="") as f:
        f.write(crlf)

    before_bytes = open(path, "rb").read()
    before = consts(path)
    check("fixture is CRLF throughout", before_bytes.count(b"\n") == before_bytes.count(b"\r\n"))

    new_val = "Stand in a hall — and speak plainly.\nNo flourish.\n\nOne more paragraph with “quotes”."
    pc.update_constant_in_file(path, "DLG_STATIC_CRITICAL", new_val)
    after_bytes = open(path, "rb").read()
    after = consts(path)

    check("new value round-trips via ast.literal_eval", after.get("DLG_STATIC_CRITICAL") == new_val)
    check("every other constant is unchanged",
          all(after[k] == v for k, v in before.items() if k != "DLG_STATIC_CRITICAL"))
    check("file is still CRLF throughout (no lone LF written)",
          after_bytes.count(b"\n") == after_bytes.count(b"\r\n"))

    # bytes outside the constant's own statement are identical
    def stmt_span(data, name):
        s = data.decode("utf-8")
        lines = s.split("\r\n")
        tree = ast.parse(s)
        for n in tree.body:
            if isinstance(n, ast.Assign) and isinstance(n.targets[0], ast.Name) \
                    and n.targets[0].id == name:
                return lines[:n.lineno - 1], lines[n.end_lineno:]
        raise AssertionError(name)
    b_head, b_tail = stmt_span(before_bytes, "DLG_STATIC_CRITICAL")
    a_head, a_tail = stmt_span(after_bytes, "DLG_STATIC_CRITICAL")
    check("lines before the constant are byte-identical", b_head == a_head)
    check("lines after the constant are byte-identical", b_tail == a_tail)

    # same value again: file is not rewritten at all
    mtime = os.path.getmtime(path)
    pc.update_constant_in_file(path, "DLG_STATIC_CRITICAL", new_val)
    check("saving an identical value leaves the file untouched",
          open(path, "rb").read() == after_bytes and os.path.getmtime(path) == mtime)

    # an LF file stays LF
    lf_path = os.path.join(tmp, "tmp_prompts_lf.py")
    with open(lf_path, "w", encoding="utf-8", newline="") as f:
        f.write(text.replace("\r\n", "\n"))
    pc.update_constant_in_file(lf_path, "DLG_STATIC_RULES_TAIL", "Plain tail — kept.\nSecond line.\n")
    check("an LF file stays LF", b"\r" not in open(lf_path, "rb").read())
    check("LF file value round-trips",
          consts(lf_path)["DLG_STATIC_RULES_TAIL"] == "Plain tail — kept.\nSecond line.\n")

    # a constant built from other names is refused, file untouched
    comp = os.path.join(tmp, "tmp_prompts_comp.py")
    with open(comp, "w", encoding="utf-8", newline="") as f:
        f.write('A = "alpha "\nB = A + "beta"\n')
    try:
        pc.update_constant_in_file(comp, "B", "x")
        refused = False
    except ValueError:
        refused = True
    check("a composed constant is refused by update_constant_in_file", refused)
    check("...and the file is untouched", open(comp, encoding="utf-8").read() == 'A = "alpha "\nB = A + "beta"\n')

    # ---- 2. the generic save path on a temp module ---------------------------
    modname = "tmp_prompt_mod"
    modpath = os.path.join(tmp, modname + ".py")
    with open(modpath, "w", encoding="utf-8", newline="") as f:
        f.write('ONE = (\r\n    "First — prompt "\r\n    "text.\\n"\r\n)\r\n'
                'TWO = "Second prompt.\\n"  # keep this comment\r\n'
                'SLOTTED = "Hello {name}, you are {role}.\\n"\r\n'
                'COMPOSED = ONE + TWO\r\n')
    sys.path.insert(0, tmp)
    mod = importlib.import_module(modname)
    seen = []
    pc.HOOKS["probe_hook"] = lambda m, c, v: seen.append((c, v))
    pc.SYSTEMS_CATALOG.append({
        "id": "probe_sys", "name": "Probe System", "target_file": "tmp_prompt_mod.py",
        "tabs": [
            pc._t("one", "One", "", modname, "ONE", rebind=("probe_hook",)),
            pc._t("two", "Two", "", modname, "TWO"),
            pc._t("slotted", "Slotted", "", modname, "SLOTTED", slots=("name", "role")),
            pc._t("composed", "Composed", "", modname, "COMPOSED"),
            pc._t("ro", "Read-only", "", modname, "TWO", readonly=True, note="why not"),
            pc._t("nothing", "No const", "", modname, None, readonly=True, note="lifted later"),
        ]})
    cfg = pc.get_system_config("probe_sys")
    check("config reads every tab", cfg["one"] == "First — prompt text.\n" and cfg["nothing"] == "")
    start_bytes = open(modpath, "rb").read()

    ok, msg = pc.save_system_config("probe_sys", dict(cfg))
    check("saving with nothing changed writes nothing", ok and open(modpath, "rb").read() == start_bytes)

    ok1, _ = pc.save_system_config("probe_sys", {"one": "First — edited text.\n"})
    ok2, _ = pc.save_system_config("probe_sys", {"two": "Second edited.\n"})
    c = consts(modpath)
    check("two tabs of one file saved back to back both survive",
          ok1 and ok2 and c["ONE"] == "First — edited text.\n" and c["TWO"] == "Second edited.\n")
    check("live module got the new value without a reload", mod.ONE == "First — edited text.\n")
    check("rebind hook ran with the new value", seen and seen[-1] == ("ONE", "First — edited text.\n"))
    raw = open(modpath, "rb").read()
    check("temp module stayed CRLF", raw.count(b"\n") == raw.count(b"\r\n"))
    check("trailing comment after a constant survives", b"# keep this comment" in raw)

    cfg = pc.get_system_config("probe_sys")
    before = open(modpath, "rb").read()
    ok, msg = pc.save_system_config("probe_sys", {"one": "  " + cfg["one"]})
    check("changed leading whitespace refused", (not ok) and "start and end" in msg)
    ok, msg = pc.save_system_config("probe_sys", {"one": cfg["one"] + "\n"})
    check("changed trailing whitespace refused", not ok)
    ok, msg = pc.save_system_config("probe_sys", {"slotted": "Hello {name}.\n"})
    check("dropping a declared slot refused, slot named", (not ok) and "{role}" in msg)
    ok, msg = pc.save_system_config("probe_sys", {"slotted": "Hello {name}, {role}, {extra}.\n"})
    check("adding an undeclared slot refused", (not ok) and "{extra}" in msg)
    ok, msg = pc.save_system_config("probe_sys", {"slotted": 'Hi {name} and {role} {"json": 1}.\n'})
    check("JSON braces are never mistaken for slots", ok)
    ok, msg = pc.save_system_config("probe_sys", {"ro": "changed"})
    check("a read-only tab refuses a changed value", (not ok) and "read-only" in msg)
    ok, msg = pc.save_system_config("probe_sys", {"nothing": "x"})
    check("a tab with no constant refuses a changed value", not ok)
    ok, msg = pc.save_system_config("probe_sys", {"composed": "flat"})
    check("a composed constant refuses a save", not ok)
    ok, msg = pc.save_system_config("probe_sys", {"nope": "x"})
    check("an unknown tab id refuses", not ok)
    ok, msg = pc.save_system_config("probe_sys", {"two": "Second edited again.\n", "ro": "changed"})
    check("a refused tab refuses the whole save before any write",
          (not ok) and consts(modpath)["TWO"] == "Second edited.\n")
    ok, msg = pc.save_system_config("no_such_system", {})
    check("an unknown system refuses", not ok)

    # reverting to the first value is an ordinary save
    ok, _ = pc.save_system_config("probe_sys", {"one": "First — prompt text.\n"})
    check("reverting a tab is just another save", ok and consts(modpath)["ONE"] == "First — prompt text.\n")

    # ---- 3. the real catalog ---------------------------------------------------
    pc.SYSTEMS_CATALOG[:] = [s for s in pc.SYSTEMS_CATALOG if s["id"] != "probe_sys"]
    ids = [s["id"] for s in pc.SYSTEMS_CATALOG]
    check("the dead referees system is gone", "referees" not in ids)
    council = next(s for s in pc.SYSTEMS_CATALOG if s["id"] == "council")
    form = next(t for t in council["tabs"] if t["id"] == "formulate_prompt")
    check("council formulate_prompt is now an editable constant", not form.get("readonly") and form.get("const") == "FORMULATE_MOTION_SYS")
    dlg = next(s for s in pc.SYSTEMS_CATALOG if s["id"] == "dialogue")
    check("dialogue's static tabs are the 7 leaf constants (the dynamic templates follow)",
          [t["const"] for t in dlg["tabs"] if t.get("group") == pc.STATIC_GROUP] == [
              "DLG_STATIC_CRITICAL", "DLG_STATIC_RULES_HEAD", "DLG_COUNCIL_RULE",
              "DLG_STATIC_RULES_TAIL", "DLG_STATIC_SCHEMA_HEAD", "DLG_COUNCIL_VOTE_KEY",
              "DLG_STATIC_SCHEMA_TAIL"])
    problems = []
    for s in pc.SYSTEMS_CATALOG:
        for t in s["tabs"]:
            try:
                val = pc._read_tab(t)
                assert isinstance(val, str), "not a string"
                if not t.get("readonly"):
                    # dry run on the real source: the rewrite must parse and round-trip
                    p = importlib.import_module(t["module"]).__file__
                    src = open(p, encoding="utf-8", newline="").read()
                    pc.replace_constant_in_source(src, t["const"], val)
            except Exception as e:
                problems.append(f"{s['id']}.{t['id']}: {e}")
    check("every editable tab is a plain literal that rewrites cleanly " + "; ".join(problems), not problems)
    for s in pc.SYSTEMS_CATALOG:
        for t in s["tabs"]:
            for h in t.get("rebind", ()):
                if h not in pc.HOOKS:
                    problems.append(h)
    check("every rebind names a real hook", not problems)

    # dialogue derived hook recomputes the four '+' names from the leaves
    ns = types.SimpleNamespace(
        DLG_STATIC_RULES_HEAD="a", DLG_COUNCIL_RULE="b", DLG_STATIC_RULES_TAIL="c",
        DLG_STATIC_SCHEMA_HEAD="d", DLG_COUNCIL_VOTE_KEY="e", DLG_STATIC_SCHEMA_TAIL="f")
    _main_saved = sys.modules.pop("main", None)  # the hook also copies onto a loaded main; the stand-in has no copies
    try:
        pc.HOOKS["dialogue_derived"](ns, "DLG_COUNCIL_RULE", "b")
    finally:
        if _main_saved is not None:
            sys.modules["main"] = _main_saved
    check("dialogue derived names recomputed from the leaves",
          (ns.DLG_STATIC_RULES, ns.DLG_STATIC_RULES_FORMAL, ns.DLG_STATIC_SCHEMA,
           ns.DLG_STATIC_SCHEMA_FORMAL) == ("ac", "abc", "df", "def"))

    # ---- 4. R1: the fake preview client writes nothing ------------------------
    import prompt_editor_api as pea  # noqa: E402
    check("FakeClient carries _is_fake_preview", getattr(pea.FakeClient(), "_is_fake_preview", False) is True)

    from db import soul  # noqa: E402

    class _NoWriteConn:
        def execute(self, *a, **k):
            raise AssertionError("a preview wrote to the DB: %r" % (a[:1],))

    row = {"id": "x1", "name": "Edda", "age": 30, "gender": "Female",
           "visible_traits": ["Pious", "Frugal"], "values": [], "soul": None}
    try:
        sheet = soul.ensure_soul(_NoWriteConn(), pea.FakeClient(), row)
        wrote = False
    except AssertionError:
        wrote = True
    check("ensure_soul writes nothing for a fake preview client", not wrote and isinstance(sheet, dict) and sheet)
    check("...and rolls no values", not row.get("values"))
    try:
        v = soul.ensure_values(_NoWriteConn(), dict(row), client=pea.FakeClient())
        wrote = False
    except AssertionError:
        wrote = True
    check("ensure_values writes nothing for a fake preview client", not wrote and v == [])

    # ---- 5. recompose: a part is saved, the constants built from it follow ----
    rmod_name = "tmp_recomp_mod"
    rpath = os.path.join(tmp, rmod_name + ".py")
    with open(rpath, "w", encoding="utf-8", newline="") as f:
        f.write('A = "x"\nOTHER = "o"\nB = A + "y"\nC = B + "z"\nD = f"{C}!"\n'
                'E = OTHER + "-" + A.replace("x", "q")\n'
                'TABLE = {"k": A, "n": 3}\nSAME = TABLE\nFIXED = "fixed"\n')
    sys.path.insert(0, tmp)
    rmod = importlib.import_module(rmod_name)
    table_id = id(rmod.TABLE)
    pc.SYSTEMS_CATALOG.append({
        "id": "probe_recomp", "name": "Recompose", "target_file": rmod_name + ".py",
        "tabs": [pc._t("a", "A", "", rmod_name, "A"),
                 pc._t("other", "Other", "", rmod_name, "OTHER"),
                 pc._t("b", "B", "", rmod_name, "B", readonly=True, note="composed"),
                 pc._t("table", "Table", "", rmod_name, "TABLE", readonly=True, note="table")]})
    check("a dict tab reads as readable text", "k: x" in pc.get_system_config("probe_recomp")["table"])
    src_before = open(rpath, "rb").read()
    ok, msg = pc.save_system_config("probe_recomp", {"a": "x2"})
    check("saving a part succeeds", ok)
    check("a constant composed from it follows (A -> B)", rmod.B == "x2y")
    check("...and the chain follows (A -> B -> C -> D)", rmod.C == "x2yz" and rmod.D == "x2yz!")
    check("...a str-method call follows too", rmod.E == "o-q2")
    check("...a dict updates IN PLACE (same object)", rmod.TABLE == {"k": "x2", "n": 3}
          and id(rmod.TABLE) == table_id and rmod.SAME is rmod.TABLE)
    check("an unrelated constant is untouched", rmod.FIXED == "fixed" and rmod.OTHER == "o")
    now = open(rpath, encoding="utf-8").read()
    check("composed lines are never rewritten on disk (only the part's line)",
          'B = A + "y"\n' in now and 'C = B + "z"\n' in now and 'TABLE = {"k": A, "n": 3}\n' in now
          and open(rpath, "rb").read() != src_before and 'A = "x2"' in now)
    ok, msg = pc.save_system_config("probe_recomp", {"other": "p"})
    check("saving another part only recomposes what reads it", ok and rmod.E == "p-q2" and rmod.B == "x2y")
    ok, msg = pc.save_system_config("probe_recomp", {"a": "x"})
    check("reverting the part reverts the chain", ok and rmod.D == "x" + "yz!" and rmod.TABLE["k"] == "x")

    # by-name importers: a stale copy is repaired and the importer's compositions follow
    imp_name = "tmp_recomp_importer"
    with open(os.path.join(tmp, imp_name + ".py"), "w", encoding="utf-8", newline="") as f:
        f.write('from tmp_recomp_mod import A\nAB = A + "!"\nUNRELATED = "u"\n')
    imp = importlib.import_module(imp_name)
    saved_dir = pc.BACKEND_DIR
    pc.BACKEND_DIR = tmp                      # the sweep only touches backend modules
    try:
        ok, msg = pc.save_system_config("probe_recomp", {"a": "x3"})
    finally:
        pc.BACKEND_DIR = saved_dir
    check("a by-name import of the part is repaired", ok and imp.A == "x3")
    check("...and the importer's own composition follows", imp.AB == "x3!" and imp.UNRELATED == "u")

    # a composition that cannot be evaluated is reported, never raised or half-applied
    bad_name = "tmp_recomp_bad"
    with open(os.path.join(tmp, bad_name + ".py"), "w", encoding="utf-8", newline="") as f:
        f.write('P = "p"\nQ = P + ""\nQ2 = Q.format()\nR = P.replace("p", "r")\n')
    bad = importlib.import_module(bad_name)
    bad.P = "p{missing}"                      # now Q2's .format() has a slot nobody fills
    upd, warn = pc._recompose(bad, {"P"})
    check("a failing composition is a warning, the others still update",
          "R" in upd and bad.R == "r{missing}" and any("Q2" in w for w in warn) and "Q2" not in upd)
    # only str methods are ever called
    calls_name = "tmp_recomp_calls"
    with open(os.path.join(tmp, calls_name + ".py"), "w", encoding="utf-8", newline="") as f:
        f.write('P = "p"\nBOOM = __import__("os").getcwd() + P\nOKAY = P.upper()\n')
    calls = importlib.import_module(calls_name)
    calls.P = "q"
    upd, warn = pc._recompose(calls, {"P"})
    check("a non-str-method call is never evaluated", "BOOM" not in upd and "OKAY" in upd)
    pc.SYSTEMS_CATALOG[:] = [s for s in pc.SYSTEMS_CATALOG if s["id"] != "probe_recomp"]

    # ---- 6. the real catalog (P1a): every live prompt constant is registered ---
    import string as _string
    systems = {s["id"]: s for s in pc.SYSTEMS_CATALOG}
    want = {
        "door_keeper": ["DOOR_HOLD_STATIC", "DOOR_RELAY_STATIC", "DOOR_RETURN_STATIC",
                        "DOOR_URGENCY_STATIC", "DOOR_ROOM_STATIC", "DOOR_REACT_STATIC"],
        "concubine": ["CONCUBINE_REACT_STATIC"],
        "edge_memory": ["STAGE1_SYSTEM", "STAGE2_SYSTEM", "STAGE2_SYSTEM_ADULT", "_ONE_SIDED_SYSTEM_NOTE"],
        "fight_taunt": ["TAUNT_SYSTEM"],
        "herald": ["_SYSTEM", "_ARRIVAL_SYSTEM", "_ARRIVAL_STANDIN_SYSTEM", "_USER", "_ARRIVAL_USER"],
        "paternity": ["PATERNITY_DECIDE_SYSTEM"],
        "line_editor": ["_EDITOR_SYS"],
        "lover_child": ["SECRET_CHILD_SYSTEM"],
        "pda_reaction": ["PDA_CHOICE_SYS"],
        "reaction_lane": ["SYSTEM"],
        "ruler_mind": ["RULER_CHOICE_SYS"],
        "seekers": ["_GUEST_RIGHT_SYSTEM"],
        "span_choice": ["SPAN_STATIC"],
        "span_chronicle": ["CHRONICLE_SYS"],
        "visits": ["STAY_ANSWER_SYS", "FAREWELL_VERDICT_SYS", "HOST_VERDICT_SYS", "COME_ANYWAY_SYS"],
        "moot": ["COURT_ROLE", "DOOM_DIRECTIVE", "READ_OUT_NARRATION"],
        "swearing": ["_VERDICT", "CLOSE_NARRATION"],
        "npc_scene_notes": ["WALK_INVITE", "BUDGET_FIRST", "PROPOSITION_MOMENT"],
        "npc_scene_tones": ["SCENE_TONES", "SCENE_TONE_BLACKMAIL_MOVER"],
        "npc_scene_lengths": ["LENGTH_RULES", "LENGTH_RULE_PASSING"],
    }
    missing = [f"{sid}:{c}" for sid, cs in want.items() for c in cs
               if sid not in systems or c not in [t["const"] for t in systems[sid]["tabs"]]]
    check("every live module-level prompt constant is a catalog tab " + ", ".join(missing), not missing)
    check("scene_consent (dead on the model path) is not registered",
          not any(t["module"].endswith("scene_consent") for s in pc.SYSTEMS_CATALOG for t in s["tabs"]))
    cats = {s["category"] for s in pc.SYSTEMS_CATALOG}
    check("every system sits in a known category",
          cats <= {"Dialogue & talk", "Doors", "Letters & news", "Visits", "Court & council",
                   "Life & memory", "Span", "World-gen", "Shared parts"})
    dup = [s["id"] for s in pc.SYSTEMS_CATALOG
           if len({t["id"] for t in s["tabs"]}) != len(s["tabs"])]
    check("tab ids are unique inside every system", not dup)
    check("system ids are unique", len(ids := [s["id"] for s in pc.SYSTEMS_CATALOG]) == len(set(ids)))

    # slots: a constant the game fills with .format / .replace declares exactly those
    # identifiers (a real {slot} an author could delete), and nothing else
    slot_problems = []
    for s in pc.SYSTEMS_CATALOG:
        for t in s["tabs"]:
            if t.get("readonly") or t.get("const") is None:
                continue
            text = pc._read_tab(t)
            found = set(pc._SLOT_RE.findall(text))
            declared = set(t.get("slots") or ())
            if found != declared:
                slot_problems.append(f"{s['id']}.{t['id']} text={sorted(found)} declared={sorted(declared)}")
            # A template filled by prompt_fill / ddp `fill()` (single pass over
            # {identifier} tokens) may hold literal JSON braces; only a
            # .format-filled one must parse as a format string.
            try:
                _msrc = open(sys.modules[t["module"]].__file__, encoding="utf-8").read()
            except Exception:
                _msrc = ""
            # The dialogue template modules are filled only by fill() (in main.py
            # and the builder modules, not in their own file).
            _by_fill = (t["module"] in ("dialogue_dynamic_prompts", "dialogue_dynamic_ext")
                        or bool(re.search(r"fill\(\s*(?:\w+\.)?" + re.escape(t["const"]) + r"\b", _msrc)))
            if declared and not _by_fill:
                try:
                    real = {x[1] for x in _string.Formatter().parse(text) if x[1]}
                except ValueError as e:
                    real = {"PARSE-ERROR " + str(e)}
                if real != declared:
                    slot_problems.append(f"{s['id']}.{t['id']} format-fields={sorted(real)} declared={sorted(declared)}")
    check("declared slots match the text and its .format fields: " + "; ".join(slot_problems), not slot_problems)

    # an editable tab that looks like a slot-less prompt may not secretly hold a {slot}
    ro = [f"{s['id']}.{t['id']}" for s in pc.SYSTEMS_CATALOG for t in s["tabs"]
          if t.get("readonly") and not t.get("note")]
    check("every read-only tab carries a note saying why", not ro)

    # the compositions, on the REAL modules, in memory only (restored at the end)
    from db import idle_engine as _ie, edge_memory_engine as _em, npc_scene as _ns, span_choice as _sc

    old = _ie.IDLE_BE_WHO_YOU_ARE
    new = "BE SOMEONE ELSE ENTIRELY."
    _ie.IDLE_BE_WHO_YOU_ARE = new
    warn = pc._propagate(_ie, "IDLE_BE_WHO_YOU_ARE", old, new)
    check("idle: editing a part updates IDLE_STATIC_RULES live", new in _ie.IDLE_STATIC_RULES and not warn)
    check("idle: the import-time invariant still holds (rules contain both parts)",
          f"\n\n{_ie.IDLE_BE_WHO_YOU_ARE}\n\n{_ie.IDLE_BODY_AND_HEART}\n\n" in _ie.IDLE_STATIC_RULES)
    check("span: the by-name copy and SPAN_STATIC follow the same edit",
          _sc.IDLE_BE_WHO_YOU_ARE == new and new in _sc.SPAN_STATIC)
    _ie.IDLE_BE_WHO_YOU_ARE = old
    pc._propagate(_ie, "IDLE_BE_WHO_YOU_ARE", new, old)
    check("...and reverting restores both", old in _ie.IDLE_STATIC_RULES and old in _sc.SPAN_STATIC
          and _sc.IDLE_BE_WHO_YOU_ARE == old)

    old_pt, old_s1, old_s2a = _em._PLAIN_TELLING, _em.STAGE1_SYSTEM, _em.STAGE2_SYSTEM_ADULT
    _em._PLAIN_TELLING = "TELL IT CROOKED.\n\n"
    warn = pc._propagate(_em, "_PLAIN_TELLING", old_pt, _em._PLAIN_TELLING)
    check("edge memory: editing the style part reaches both stages and the adult variants",
          "TELL IT CROOKED." in _em.STAGE1_SYSTEM and "TELL IT CROOKED." in _em.STAGE2_SYSTEM
          and "TELL IT CROOKED." in _em.STAGE1_SYSTEM_ADULT and "TELL IT CROOKED." in _em.STAGE2_SYSTEM_ADULT
          and _em.SYSTEM_PROMPT == _em.STAGE1_SYSTEM and not warn)
    check("edge memory: the adult licence is still only in the grown variants",
          _em._ADULT_LICENCE in _em.STAGE1_SYSTEM_ADULT and _em._ADULT_LICENCE not in _em.STAGE1_SYSTEM)
    _em._PLAIN_TELLING = old_pt
    pc._propagate(_em, "_PLAIN_TELLING", "TELL IT CROOKED.\n\n", old_pt)
    check("edge memory: reverting restores the original prompts",
          _em.STAGE1_SYSTEM == old_s1 and _em.STAGE2_SYSTEM_ADULT == old_s2a)

    old_mv = _ns.SCENE_TONE_RECRUIT_MOVER
    tones_id = id(_ns.SCENE_TONES)
    _ns.SCENE_TONE_RECRUIT_MOVER = "PROBE MOVER TEXT"
    pc._propagate(_ns, "SCENE_TONE_RECRUIT_MOVER", old_mv, _ns.SCENE_TONE_RECRUIT_MOVER)
    check("npc_scene: SCENE_TONES follows an edited tone text, in place",
          _ns.SCENE_TONES["recruit"]["mover"] == "PROBE MOVER TEXT" and id(_ns.SCENE_TONES) == tones_id)
    _ns.SCENE_TONE_RECRUIT_MOVER = old_mv
    pc._propagate(_ns, "SCENE_TONE_RECRUIT_MOVER", "PROBE MOVER TEXT", old_mv)
    old_lr = _ns.LENGTH_RULE_DATE
    _ns.LENGTH_RULE_DATE = "\nPROBE LENGTH"
    pc._propagate(_ns, "LENGTH_RULE_DATE", old_lr, _ns.LENGTH_RULE_DATE)
    check("npc_scene: LENGTH_RULES follows an edited rule", _ns.LENGTH_RULES["date"] == "\nPROBE LENGTH")
    _ns.LENGTH_RULE_DATE = old_lr
    pc._propagate(_ns, "LENGTH_RULE_DATE", "\nPROBE LENGTH", old_lr)
    check("npc_scene: tables restored", _ns.LENGTH_RULES["date"] == old_lr
          and _ns.SCENE_TONES["recruit"]["mover"] == old_mv)

    # a by-name importer of a real part: span_pursuits holds CHRONICLE_SYS
    from db import span_tables as _st, span_pursuits as _sp
    old_c = _st.CHRONICLE_SYS
    probe_c = old_c + " PROBE"
    _st.CHRONICLE_SYS = probe_c
    pc._propagate(_st, "CHRONICLE_SYS", old_c, probe_c)
    check("span_pursuits' by-name copy of CHRONICLE_SYS follows a save", _sp.CHRONICLE_SYS == probe_c)
    _st.CHRONICLE_SYS = old_c
    pc._propagate(_st, "CHRONICLE_SYS", probe_c, old_c)
    check("...and restores", _sp.CHRONICLE_SYS == old_c)

    # ---- 7. a revert puts the author's own layout back, byte for byte --------
    rv_path = os.path.join(tmp, "tmp_revert_layout.py")
    with open(src_real, encoding="utf-8", newline="") as f:
        _rv_src = f.read().replace("\r\n", "\n").replace("\n", "\r\n")
    with open(rv_path, "w", encoding="utf-8", newline="") as f:
        f.write(_rv_src)
    _rv_before = open(rv_path, "rb").read()
    _rv_orig = consts(rv_path)["DLG_STATIC_CRITICAL"]
    pc.update_constant_in_file(rv_path, "DLG_STATIC_CRITICAL", _rv_orig + " [edit]")
    check("an edit rewrites the constant", consts(rv_path)["DLG_STATIC_CRITICAL"] == _rv_orig + " [edit]")
    pc.update_constant_in_file(rv_path, "DLG_STATIC_CRITICAL", _rv_orig)
    check("saving the original value back restores the file byte for byte",
          open(rv_path, "rb").read() == _rv_before)
finally:
    sys.path[:] = [p for p in sys.path if p != tmp]
    shutil.rmtree(tmp, ignore_errors=True)

print(f"\n{len(PASSED)} passed, {len(FAILED)} failed")
for f in FAILED:
    print("  FAILED: " + f)
sys.exit(1 if FAILED else 0)
