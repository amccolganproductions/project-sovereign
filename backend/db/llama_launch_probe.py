"""llama_launch probe -- the ONE place a llama-server argv is built.

Offline: no llama, no GPU, no world. Pins:

  * every tier x model argv with all files present: fit tiers carry
    `--fit on --fit-target 1200` (900 for the E4B, which fits
    whole), `-ub 2048 -b 2048`,
    NO --ctx-checkpoints (llama.cpp default), `--cache-ram 0` (4096 wedged
    slot 1, 10-31), `-c 49152`,
    --swa-full for the E4B only on a fit tier, MTP flags for the 26B (n-max 2)
    and the E4B (its own drafter, n-max 3), and NO --n-gpu-layers / --n-cpu-moe
    (fit refuses to adjust anything the user set -- why b9412's fit aborted
    on the 8 GB card);
  * the 'performance' and 'ultra' argv are EXACTLY what main.start_ai_server
    built before the b11541 move (the lists below were pasted from it);
  * a missing drafter -> launch without -md, and say so; a missing E4B
    file -> the 26B, and say so; e4b + ultra -> still the 31B;
    the E4B is the Fast model and Qwen 9B is removed (LEGACY_MODELS maps a
    saved 'qwen9b' to 'e4b'; its .gguf stays in UNSHIPPED);
  * auto_tier by FREE VRAM, never ultra; legacy 'lowvram'/'cpu' -> 'auto';
  * classify_crash on the real 2026-10-09 old-driver crash lines, OOM first;
  * no argv contains --no-mmap or --mlock (gone in b11541).

    backend/.venv/Scripts/python.exe backend/db/run_probes.py --probe llama_launch_probe
"""
import os
import shutil
import sys
import tempfile

_HERE = os.path.dirname(os.path.abspath(__file__))
_BACKEND = os.path.dirname(_HERE)
if _BACKEND not in sys.path:
    sys.path.insert(0, _BACKEND)
# Direct runs from a model-less worktree must still exercise the local llama-server paths.
os.environ.setdefault("SOVEREIGN_PROBE", "1")

import llama_launch as L  # noqa: E402

passed = failed = 0


def check(name, ok, detail=""):
    global passed, failed
    if ok:
        passed += 1
        print(f"  PASS {name}")
    else:
        failed += 1
        print(f"  FAIL {name} {detail}")


_work = os.environ.get("SOVEREIGN_PROBE_WORK_DIR") or tempfile.gettempdir()
root = tempfile.mkdtemp(prefix="llama_launch_probe_", dir=_work)
try:
    models = os.path.join(root, "models")
    os.makedirs(models)
    os.makedirs(os.path.join(root, "ai"))
    paths = L.default_paths(root)
    for k, p in paths.items():
        if k != "exe" and p:      # a model with no drafter has an empty path
            open(p, "w").close()
    exe = paths["exe"]
    M26, D26 = paths["model_26b"], paths["drafter_26b"]
    ME4, DE4 = paths["model_e4b"], paths["drafter_e4b"]
    M31 = paths["model_31b"]

    def flag(argv, f):
        return argv[argv.index(f) + 1] if f in argv else None

    # ---- today's argv, pasted from main.start_ai_server before the change ----
    TODAY_PERFORMANCE = [
        exe, "-m", M26, "--port", "8080", "--metrics", "--n-gpu-layers", "99",
        "-c", "49152", "-np", "2",
        "--slot-prompt-similarity", "0.6", "--cache-reuse", "256", "--swa-full",
        "-fa", "on", "-ctk", "q8_0", "-ctv", "q8_0", "--reasoning", "off",
        "--cache-ram", "0", "--load-mode", "none"]
    TODAY_ULTRA = [
        exe, "-m", M31, "--port", "8080", "--metrics", "--n-gpu-layers", "99",
        "-c", "73728", "-np", "2",
        "--slot-prompt-similarity", "0.6", "--cache-reuse", "256",
        "-fa", "on", "-ctk", "q8_0", "-ctv", "q8_0", "--reasoning", "off",
        "--cache-ram", "0", "--load-mode", "none"]

    print("--- performance / ultra are today's argv ---")
    argv, notes = L.build_argv("performance", "26b", paths)
    check("performance 26b == today's", argv == TODAY_PERFORMANCE, str(argv))
    check("performance 26b has no notes", notes == [], str(notes))
    argv, notes = L.build_argv("ultra", "26b", paths)
    check("ultra == today's (31B, no --swa-full, no MTP)", argv == TODAY_ULTRA, str(argv))
    argv, _ = L.build_argv("ultra", "e4b", paths)
    check("e4b + ultra -> still the 31B, still today's", argv == TODAY_ULTRA, str(argv))

    print("--- every tier x model, all files present ---")
    check("tier order", list(L.TIERS) == ["low", "balanced", "mid16", "performance", "ultra"],
          str(list(L.TIERS)))
    for tier in L.TIERS:
        for model in ("26b", "e4b"):
            argv, notes = L.build_argv(tier, model, paths)
            tag = f"{tier}/{model}"
            check(f"{tag}: no --no-mmap / --mlock",
                  "--no-mmap" not in argv and "--mlock" not in argv)
            check(f"{tag}: no --n-cpu-moe", "--n-cpu-moe" not in argv)
            check(f"{tag}: port, cache flags, reasoning off",
                  flag(argv, "--port") == "8080"
                  and flag(argv, "--slot-prompt-similarity") == "0.6"
                  and flag(argv, "--cache-reuse") == "256"
                  and flag(argv, "-fa") == "on"
                  and flag(argv, "-ctk") == "q8_0" and flag(argv, "-ctv") == "q8_0"
                  and flag(argv, "--reasoning") == "off")
            if tier == "ultra":
                check(f"{tag}: 31B, no fit, no MTP",
                      flag(argv, "-m") == M31 and "--fit" not in argv and "-md" not in argv)
                continue
            if tier == "performance" and model == "26b":
                check(f"{tag}: no fit, ngl 99, no MTP",
                      "--fit" not in argv and flag(argv, "--n-gpu-layers") == "99"
                      and "-md" not in argv)
                continue
            e4b = model == "e4b"
            small = e4b
            check(f"{tag}: fit on, no -ngl",
                  flag(argv, "--fit") == "on" and "--n-gpu-layers" not in argv
                  and "-ngl" not in argv)
            check(f"{tag}: fit-target {900 if small else 1200}",
                  flag(argv, "--fit-target") == ("900" if small else "1200"),
                  str(flag(argv, "--fit-target")))
            check(f"{tag}: -ub 2048 -b 2048, no --ctx-checkpoints",
                  flag(argv, "-ub") == "2048" and flag(argv, "-b") == "2048"
                  and "--ctx-checkpoints" not in argv)
            check(f"{tag}: -c 49152 and --cache-ram 0 (4096 wedged slot 1, 10-31)",
                  flag(argv, "-c") == "49152" and flag(argv, "--cache-ram") == "0")
            check(f"{tag}: --swa-full iff E4B", ("--swa-full" in argv) == e4b)
            check(f"{tag}: right weights",
                  flag(argv, "-m") == (ME4 if e4b else M26))
            check(f"{tag}: c / np are the tier's",
                  flag(argv, "-c") == str(L.TIERS[tier]["c"])
                  and flag(argv, "-np") == str(L.TIERS[tier]["np"]))
            check(f"{tag}: its OWN drafter, draft-mtp, n-max {3 if e4b else 2}",
                  flag(argv, "-md") == (DE4 if e4b else D26)
                  and flag(argv, "--spec-type") == "draft-mtp"
                  and flag(argv, "--spec-draft-n-max") == ("3" if e4b else "2"))
            check(f"{tag}: no notes", notes == [], str(notes))
    check("tier specs", (L.TIERS["low"]["c"], L.TIERS["balanced"]["c"], L.TIERS["mid16"]["c"])
          == (49152, 49152, 49152))
    for tier in L.TIERS:
        for model in ("26b", "e4b"):
            check(f"{tier}/{model}: never --ctx-checkpoints 1",
                  flag(L.build_argv(tier, model, paths)[0], "--ctx-checkpoints") != "1")

    print("--- missing files ---")
    p2 = dict(paths, drafter_26b=os.path.join(models, "absent-drafter.gguf"))
    argv, notes = L.build_argv("low", "26b", p2)
    check("26B drafter missing -> no -md and a note",
          "-md" not in argv and "--spec-type" not in argv and len(notes) == 1, str((argv, notes)))
    p3 = dict(paths, drafter_e4b=os.path.join(models, "absent-drafter.gguf"))
    argv, notes = L.build_argv("low", "e4b", p3)
    check("E4B drafter missing (as on the dev PC, 11-10) -> the E4B, no -md, and a note",
          flag(argv, "-m") == ME4 and "-md" not in argv and "--spec-type" not in argv
          and "--swa-full" in argv and len(notes) == 1, str((argv, notes)))
    argv, _ = L.build_argv("low", "e4b", p2)
    check("never the 26B drafter for the E4B", flag(argv, "-md") == DE4)
    p6 = dict(paths, model_e4b=os.path.join(models, "absent.gguf"))
    argv, notes = L.build_argv("low", "e4b", p6)
    check("E4B weights missing -> the 26B and its drafter, with a note",
          flag(argv, "-m") == M26 and flag(argv, "-md") == D26 and "--swa-full" not in argv
          and flag(argv, "--fit-target") == "1200" and len(notes) == 1, str((argv, notes)))
    p5 = dict(paths, model_31b=os.path.join(models, "absent.gguf"))
    argv, notes = L.build_argv("ultra", "26b", p5)
    check("31B missing -> the default weights, with a note",
          flag(argv, "-m") == M26 and len(notes) == 1, str((argv, notes)))
    argv, _ = L.build_argv("low", "26b", paths, fit_target_extra=1024)
    check("fit_target_extra widens the margin", flag(argv, "--fit-target") == "2224")

    print("--- auto_tier / legacy / ladder ---")
    for (total, free), want in {(8, 7.0): "low", (12, 10.5): "balanced",
                                (16, 14.5): "mid16", (24, 23): "performance",
                                (32, 30): "performance", (6, 5.5): "low"}.items():
        got = L.auto_tier(total, free)
        check(f"auto_tier({total}, {free}) == {want}", got == want, got)
    check("auto never picks ultra",
          all(L.auto_tier(t, f) != "ultra" for t, f in ((32, 31), (48, 47), (96, 90))))
    check("below 7 GB total is flagged, 8 GB is not",
          L.below_minimum(6) and not L.below_minimum(8))
    check("legacy lowvram -> auto", L.normalize_tier_setting("lowvram") == "auto")
    check("legacy cpu -> auto", L.normalize_tier_setting("cpu") == "auto")
    check("real tiers and auto survive",
          all(L.normalize_tier_setting(t) == t for t in list(L.TIERS) + ["auto"]))
    check("junk -> auto", L.normalize_tier_setting("bogus") == "auto")
    check("fallback ladder",
          L.FALLBACK_LADDER == ["ultra", "performance", "mid16", "balanced", "low"])
    check("model choice normalises", L.normalize_model("26b") == "26b"
          and L.normalize_model("e4b") == "e4b"
          and L.normalize_model("zzz") == "26b")
    check("legacy qwen9b normalises to Fast e4b",
          L.normalize_model("qwen9b") == "e4b"
          and L.LEGACY_MODELS.get("qwen9b") == "e4b")
    check("the E4B is the Fast model", L.FAST_MODEL == "e4b")
    check("unpicked default: Fast (E4B) on Low, the 26B from 12 GB up (user 10-31)",
          L.default_model_for("low", paths) == "e4b"
          and all(L.default_model_for(t, paths) == "26b"
                  for t in ("balanced", "mid16", "performance", "ultra")))
    check("an absent Fast model leaves Low on the 26B",
          L.default_model_for("low", dict(paths, model_e4b=os.path.join(models, "absent.gguf"))) == "26b")
    check("a saved 'qwen9b' reads as the Fast E4B",
          L.installed_choice("qwen9b", paths) == "e4b")
    no_fast = dict(paths, model_e4b=os.path.join(models, "absent.gguf"))
    pick = L.installed_choice("qwen9b", no_fast)
    check("...and runs the 26B (build_argv's own fallback) when the E4B is gone too",
          flag(L.build_argv("low", pick, no_fast)[0], "-m") == M26, pick)
    check("installed_choice leaves a shipped choice alone",
          L.installed_choice("26b", paths) == "26b" and L.installed_choice("e4b", paths) == "e4b"
          and L.installed_choice("e4b", dict(paths, model_e4b=os.path.join(models, "absent.gguf"))) == "e4b"
          and L.installed_choice("zzz", paths) == "26b")

    print("--- classify_crash ---")
    check("real driver crash line 1 -> driver",
          L.classify_crash("ggml-cuda.cu:103: CUDA error") == "driver")
    check("real driver crash line 2 -> driver",
          L.classify_crash("E CUDA error: the provided PTX was compiled with an "
                           "unsupported toolchain.") == "driver")
    check("bare CUDA error -> driver", L.classify_crash("CUDA error") == "driver")
    check("no kernel image -> driver",
          L.classify_crash("no kernel image is available for execution") == "driver")
    check("'CUDA error: out of memory' -> oom (OOM wins)",
          L.classify_crash("CUDA error: out of memory") == "oom")
    check("'cudaMalloc failed: out of memory' -> oom",
          L.classify_crash("cudaMalloc failed: out of memory") == "oom")
    check("failed to allocate -> oom", L.classify_crash("failed to allocate buffer") == "oom")
    check("empty -> unknown", L.classify_crash("") == "unknown")
    check("None -> unknown", L.classify_crash(None) == "unknown")
    check("noise -> unknown", L.classify_crash("llama_model_loader: loaded meta") == "unknown")

    print("--- the Fast model ships; Qwen is removed ---")
    check("the E4B ships and is offered as Fast",
          "gemma-4-E4B-it-qat-UD-Q4_K_XL.gguf" not in L.UNSHIPPED
          and not L.MODELS["e4b"].get("optional")
          and L.MODELS["e4b"]["label"] == "Fast (E4B)"
          and L.MODELS["e4b"].get("fits") and not L.MODELS["e4b"].get("args"))
    check("qwen9b is removed from MODELS and default_paths",
          "qwen9b" not in L.MODELS and "model_qwen9b" not in paths)
    check("Qwen 9B gguf stays in UNSHIPPED so a stray file never ships",
          "Qwen3.5-9B-UD-Q4_K_XL.gguf" in L.UNSHIPPED)

    print("--- runtime record ---")
    rp = os.path.join(root, "worlds", "llama_runtime.json")
    check("absent record reads None", L.read_runtime(rp) is None)
    L.write_runtime({"tier": "low", "model": "26b", "argv": [exe, "-m", M26]}, rp)
    rec = L.read_runtime(rp)
    check("record round-trips", rec == {"tier": "low", "model": "26b", "argv": [exe, "-m", M26]},
          str(rec))
finally:
    shutil.rmtree(root, ignore_errors=True)

print(f"\n{passed} passed, {failed} failed")
sys.exit(1 if failed else 0)
