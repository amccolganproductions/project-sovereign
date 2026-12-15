"""
Project Sovereign - Distributable Package Generator
Builds a standalone, relocatable distributable build of Project Sovereign for Windows.
Standard library only.
"""
import argparse
import json
import os
import re
import shutil
import stat
import subprocess
import sys


def is_link_or_reparse(path):
    try:
        if os.path.islink(path):
            return True
        if sys.platform == "win32":
            st = os.lstat(path)
            reparse = getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0x400)
            if hasattr(st, "st_file_attributes") and bool(st.st_file_attributes & reparse):
                return True
    except Exception:
        pass
    return False


def find_main_repo(path):
    marker = os.path.join(".claude", "worktrees") + os.sep
    idx = (path + os.sep).find(marker)
    if idx != -1:
        main_root = path[:idx].rstrip(os.sep)
        if os.path.isdir(main_root):
            return main_root
    try:
        r = subprocess.run(["git", "rev-parse", "--git-common-dir"],
                           cwd=path, capture_output=True, text=True)
        if r.returncode == 0 and r.stdout.strip():
            common = os.path.abspath(os.path.join(path, r.stdout.strip()))
            if os.path.basename(common).lower() == ".git":
                parent = os.path.dirname(common)
                if os.path.isdir(parent):
                    return parent
    except Exception:
        pass
    return path


def read_pyvenv_home(cfg_path):
    if not os.path.isfile(cfg_path):
        return None
    try:
        with open(cfg_path, "r", encoding="utf-8") as f:
            for line in f:
                stripped = line.strip()
                if stripped.startswith("home") and "=" in stripped:
                    return stripped.split("=", 1)[1].strip()
    except Exception:
        pass
    return None


def format_size(bytes_num):
    for unit in ["B", "KB", "MB", "GB", "TB"]:
        if bytes_num < 1024.0:
            return f"{bytes_num:.2f} {unit}"
        bytes_num /= 1024.0
    return f"{bytes_num:.2f} PB"


def scan_tree(src_dir, ignore_func=None):
    total_bytes = 0
    file_count = 0
    if is_link_or_reparse(src_dir) or not os.path.exists(src_dir):
        return 0, 0
    if os.path.isfile(src_dir):
        return os.path.getsize(src_dir), 1

    for root, dirs, files in os.walk(src_dir):
        names = dirs + files
        ignored = ignore_func(root, names) if ignore_func else set()
        dirs[:] = [d for d in dirs if d not in ignored]
        for f in files:
            if f not in ignored:
                full_path = os.path.join(root, f)
                try:
                    total_bytes += os.path.getsize(full_path)
                    file_count += 1
                except OSError:
                    pass
    return total_bytes, file_count


def default_ignore(directory, names):
    ignored = set()
    for name in names:
        full = os.path.join(directory, name)
        if name == "__pycache__":
            ignored.add(name)
            continue
        if is_link_or_reparse(full):
            print(f"[warning] Skipping junction/symlink: {full}")
            ignored.add(name)
            continue
    return ignored


# Slimming (user 11-21: ~60,000 files took ~30 min to copy off a USB stick).
# Only folders nothing imports at play time, inside a venv's site-packages:
#   - every "tests" folder (the packages' own test suites, ~5,000 files);
#   - comfyui_embedded_docs (12,000 help pages for ComfyUI's web editor, which
#     the game never opens; ComfyUI logs one info line and boots without it,
#     app/frontend_management.embedded_docs_path);
#   - torch/include (9,000 C++ headers, used only to compile torch extensions).
#   - OpenGL (PyOpenGL, 2,900 files): only ComfyUI's GLSL shader node
#     (comfy_extras/nodes_glsl.py) imports it; the portrait workflow never uses
#     that node, and ComfyUI logs its import failure and boots on;
#   - pip (440 files a venv): nothing installs packages at play time.
# The workflow-template packages stay: ComfyUI logs ERRORs without them.
# setuptools stays: some libraries import pkg_resources at run time.
_SLIM_SITE_DIRS = {"comfyui_embedded_docs", "OpenGL", "pip"}

# And in the two bundled Python runtimes (top level, then Lib/): the manual,
# the C headers, and the Tk GUI toolkit - nothing in the backend or ComfyUI
# imports tkinter (grep 11-21).
_SLIM_RUNTIME_TOP = {"Doc", "include", "tcl"}
_SLIM_RUNTIME_LIB = {"tkinter", "idlelib", "turtledemo", "test"}


def make_runtime_ignore(runtime_root):
    root = os.path.normcase(os.path.abspath(runtime_root))
    lib = os.path.join(root, "lib")

    def runtime_ignore(directory, names):
        ignored = default_ignore(directory, names)
        here = os.path.normcase(os.path.abspath(directory))
        for name in names:
            if name in ignored or not os.path.isdir(os.path.join(directory, name)):
                continue
            if (here == root and name in _SLIM_RUNTIME_TOP) or \
                    (here == lib and name in _SLIM_RUNTIME_LIB) or \
                    _slim_ignored(directory, name):
                ignored.add(name)
        return ignored
    return runtime_ignore


def _slim_ignored(directory, name):
    d = directory.replace("\\", "/").lower().rstrip("/")
    if "/site-packages" not in d:
        return False
    if name == "tests":
        return True
    if d.endswith("/site-packages") and name in _SLIM_SITE_DIRS:
        return True
    if d.endswith("/site-packages/torch") and name == "include":
        return True
    return False


def venv_ignore(directory, names):
    ignored = default_ignore(directory, names)
    for name in names:
        if name not in ignored and _slim_ignored(directory, name) \
                and os.path.isdir(os.path.join(directory, name)):
            ignored.add(name)
    return ignored


def backend_ai_ignore(directory, names):
    ignored = set()
    for name in names:
        full = os.path.join(directory, name)
        if name == "__pycache__":
            ignored.add(name)
            continue
        if is_link_or_reparse(full):
            print(f"[warning] Skipping junction/symlink: {full}")
            ignored.add(name)
            continue
        if name.lower() in ("cuda12", "vulkan", "cpu"):
            ignored.add(name)
            continue
    return ignored


def make_comfy_ignore(comfy_root):
    def comfy_ignore(directory, names):
        ignored = set()
        rel = os.path.relpath(directory, comfy_root)
        for name in names:
            full = os.path.join(directory, name)
            if name == "__pycache__" or name == ".git":
                ignored.add(name)
                continue
            if _slim_ignored(directory, name) and os.path.isdir(full):
                ignored.add(name)
                continue
            if is_link_or_reparse(full):
                print(f"[warning] Skipping junction/symlink: {full}")
                ignored.add(name)
                continue
            if rel == ".":
                if name in ("output", "temp", "user"):
                    ignored.add(name)
                    continue
            if rel == "input" or rel.startswith("input" + os.sep):
                ignored.add(name)
                continue
            if rel == "models" or rel.startswith("models" + os.sep):
                if os.path.isfile(full):
                    try:
                        if os.path.getsize(full) > 1024 * 1024:
                            ignored.add(name)
                    except OSError:
                        pass
        return ignored
    return comfy_ignore


def make_models_ignore(no_gguf=False):
    def backend_models_ignore(directory, names):
        ignored = set()
        for name in names:
            full = os.path.join(directory, name)
            if name == "__pycache__":
                ignored.add(name)
                continue
            if is_link_or_reparse(full):
                print(f"[warning] Skipping junction/symlink: {full}")
                ignored.add(name)
                continue
            low = name.lower()
            if low.endswith(".part"):
                ignored.add(name)
                continue
            if no_gguf and low.endswith(".gguf"):
                ignored.add(name)
                continue
            if "31b" in low:
                ignored.add(name)
                continue
            # Only the llama models the launcher's tiers name ship: a .gguf left in
            # backend/models from a benchmark (Qwen3.8-27B, 20 GB, 10-22) is not the game's.
            if low.endswith(".gguf") and name not in _launcher_ggufs():
                print(f"[info] Skipping model the launcher never names: {name}")
                ignored.add(name)
                continue
            if name in _unshipped_ggufs():
                print(f"[info] Skipping model on trial (llama_launch.UNSHIPPED): {name}")
                ignored.add(name)
                continue
        return ignored
    return backend_models_ignore


_DEV_BACKEND_FILES = {
    "backend/db/run_probes.py",
    "backend/db/probe_baseline.json",
    "backend/db/probe_tiers.json",
    "backend/prompt_editor_api.py",
    "backend/prompt_catalog.py",
    "backend/prompt_bench.py",
    "backend/portrait_bench.py",
    "backend/portrait_probe.py",
    "backend/scratch_test.py",
    "backend/check_children.py",
    "backend/check_db.py",
    "backend/last_big_prompt.txt",
    "backend/adult_mode.local.txt",
}


def _is_dev_backend_file(rel):
    p = rel.replace("\\", "/")
    if p in _DEV_BACKEND_FILES or p.endswith("_probe.py"):
        return True
    if p.startswith("backend/tests/") or p.startswith("backend/db/probe_site/"):
        return True
    return p.startswith("backend/test_") and p.endswith(".py")


def _unshipped_ggufs():
    """Weights llama_launch marks `optional` (on trial): never shipped yet."""
    backend = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "backend")
    if backend not in sys.path:
        sys.path.insert(0, backend)
    import llama_launch
    return set(llama_launch.UNSHIPPED)


def _launcher_ggufs():
    src = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "backend", "llama_launch.py")
    with open(src, encoding="utf-8") as f:
        return set(re.findall(r'"([^"]+\.gguf)"', f.read()))


_NVIDIA_CHECK = """REM 1. NVIDIA GPU / driver requirement check
where nvidia-smi >nul 2>&1 && nvidia-smi >nul 2>&1
if errorlevel 1 (
  echo No NVIDIA driver found. On an AMD card: in the game open Settings, Graphics card,
  echo and choose "AMD or other ^(Vulkan^)". The game needs a card with 8 GB or more.
)
"""


def _write_api_launcher(template_play, dst):
    """The API edition's launcher: the normal one, less the NVIDIA check
    (the provider and key are chosen in-game in Settings > Model)."""
    with open(template_play, encoding="utf-8", newline="") as f:
        text = f.read()
    nl = "\r\n" if "\r\n" in text else "\n"
    check = _NVIDIA_CHECK.replace("\n", nl)
    if check not in text:
        sys.exit("Error: Play Sovereign.bat template changed - update make_dist._write_api_launcher.")
    text = text.replace(check + nl, "") if (check + nl) in text else text.replace(check, "")
    text = text.replace("Starting the mind engine (backend + local Gemma)...",
                        "Starting the mind engine (backend + cloud API)...")
    with open(dst, "w", encoding="utf-8", newline="") as f:
        f.write(text)


def main():
    parser = argparse.ArgumentParser(description="Build Project Sovereign distributable package.")
    parser.add_argument("--out", required=True, help="Destination directory for distributable package")
    parser.add_argument("--source", default=None, help="Repository root (default: parent of tools/)")
    parser.add_argument("--comfy", default=None, help="ComfyUI directory (default: SOVEREIGN_COMFY_DIR or <source>/../ComfyUI)")
    parser.add_argument("--py313", default=None, help="Python 3.13 directory (default: home from backend/.venv/pyvenv.cfg)")
    parser.add_argument("--py312", default=None, help="Python 3.12 directory (default: home from comfy/.venv/pyvenv.cfg)")
    parser.add_argument("--anny", default=None,
                        help="The wooden-figure baker's venv (default: ~/Documents/sovereign-envs/anny)")
    parser.add_argument("--world", action="append", default=None,
                        help="World under backend/worlds to include; repeat for several. The FIRST is the active world (default: none)")
    parser.add_argument("--tutorial", action="append", default=None,
                        help="Tutorial template under backend/tutorials to ship (repeat for several): "
                             "the start menu's Tutorial Worlds copies it into a new world per game")
    parser.add_argument("--force", action="store_true", help="Overwrite non-empty --out directory")
    parser.add_argument("--api", action="store_true",
                        help="The API edition: cloud models over the network, "
                             "no models, no llama builds, no ComfyUI / Python 3.12; "
                             "shipped worlds raised to the romance floor of 18")
    parser.add_argument("--no-gguf", action="store_true",
                        help="Unbundled local edition: skip *.gguf dialogue weights "
                             "(players download on first launch via Settings > Model)")
    parser.add_argument("--dry-run", action="store_true", help="Print plan and total size without copying")
    args = parser.parse_args()
    if args.api and args.no_gguf:
        sys.exit("Error: --api and --no-gguf are mutually exclusive.")
    edition = "api" if args.api else ("local-unbundled" if args.no_gguf else "local-bundled")

    tools_dir = os.path.dirname(os.path.abspath(__file__))
    source = os.path.abspath(args.source if args.source else os.path.dirname(tools_dir))
    main_repo = find_main_repo(source)
    out = os.path.abspath(args.out)

    # 1. Refusal checks
    source_norm = os.path.normcase(source)
    out_norm = os.path.normcase(out)
    if out_norm == source_norm or out_norm.startswith(source_norm + os.sep):
        sys.exit(f"Error: --out directory ({out}) cannot be inside --source repository ({source}).")

    main_repo_norm = os.path.normcase(main_repo)
    if out_norm == main_repo_norm or out_norm.startswith(main_repo_norm + os.sep):
        sys.exit(f"Error: --out directory ({out}) cannot be inside repository ({main_repo}).")

    if os.path.exists(out):
        if os.path.isfile(out):
            sys.exit(f"Error: --out path ({out}) is an existing file, not a directory.")
        if os.listdir(out) and not args.force:
            sys.exit(f"Error: --out directory ({out}) exists and is not empty. Use --force to overwrite.")

    # 2. Require game/dist/index.html to exist
    dist_index = os.path.join(source, "game", "dist", "index.html")
    if not os.path.exists(dist_index) and args.dry_run:
        main_dist_index = os.path.join(main_repo, "game", "dist", "index.html")
        if os.path.exists(main_dist_index):
            dist_index = main_dist_index
    if not os.path.exists(dist_index):
        sys.exit(
            f"Error: Built client not found at {dist_index}.\n"
            "The client must be built before creating a distributable.\n"
            "Run production build first (e.g. VITE_SOVEREIGN_DIST=1 npm run build in game/)."
        )
    dist_dir = os.path.dirname(dist_index)

    # 3. Resolve ComfyUI directory
    comfy = args.comfy
    if not comfy:
        comfy = os.environ.get("SOVEREIGN_COMFY_DIR")
    if not comfy:
        cand = os.path.normpath(os.path.join(source, "..", "ComfyUI"))
        if os.path.isdir(cand):
            comfy = cand
        else:
            cand_main = os.path.normpath(os.path.join(main_repo, "..", "ComfyUI"))
            if os.path.isdir(cand_main):
                comfy = cand_main
            else:
                comfy = cand

    comfy = os.path.abspath(comfy)
    if not os.path.isdir(comfy):
        if not args.api:
            sys.exit(f"Error: ComfyUI directory not found at {comfy}. Specify with --comfy or set SOVEREIGN_COMFY_DIR.")
        comfy = None        # the API edition ships no painter

    # 4. Resolve Python 3.13 directory
    py313 = args.py313
    if not py313:
        cfg = os.path.join(source, "backend", ".venv", "pyvenv.cfg")
        if not os.path.exists(cfg):
            cfg = os.path.join(main_repo, "backend", ".venv", "pyvenv.cfg")
        py313 = read_pyvenv_home(cfg)
        if not py313:
            sys.exit(f"Error: Could not determine Python 3.13 home from {cfg}. Specify with --py313.")

    py313 = os.path.abspath(py313)
    if not os.path.isdir(py313):
        sys.exit(f"Error: Python 3.13 directory not found at {py313}.")

    # 5. Resolve Python 3.12 directory
    py312 = args.py312
    if args.api:
        py312 = None        # only ComfyUI needs it
    else:
        if not py312:
            cfg = os.path.join(comfy, ".venv", "pyvenv.cfg")
            py312 = read_pyvenv_home(cfg)
            if not py312:
                sys.exit(f"Error: Could not determine Python 3.12 home from ComfyUI venv ({cfg}). Specify with --py312.")

        py312 = os.path.abspath(py312)
        if not os.path.isdir(py312):
            sys.exit(f"Error: Python 3.12 directory not found at {py312}.")

    # 6. Resolve template files
    template_dir = os.path.join(tools_dir, "dist_template")
    if not os.path.isdir(template_dir):
        template_dir = os.path.join(main_repo, "tools", "dist_template")

    template_play = os.path.join(template_dir, "Play Sovereign.bat")
    template_stop = os.path.join(template_dir, "Stop Sovereign.bat")
    template_readme = os.path.join(template_dir, "README.txt")
    template_models_readme = os.path.join(template_dir, "models_README.txt")

    template_readme_api = os.path.join(template_dir, "README_API.txt")
    if args.api:
        template_readme = template_readme_api
    for tf in (template_play, template_stop, template_readme, template_models_readme):
        if not os.path.isfile(tf):
            sys.exit(f"Error: Required template file missing: {tf}")

    # 7. Resolve backend assets (.venv, ai, models, worlds)
    backend_venv = os.path.join(source, "backend", ".venv")
    if not os.path.isdir(backend_venv):
        backend_venv = os.path.join(main_repo, "backend", ".venv")
    if not os.path.isdir(backend_venv):
        sys.exit(f"Error: Backend virtual environment not found at {backend_venv}.")

    backend_ai = os.path.join(source, "backend", "ai")
    if not os.path.isdir(backend_ai):
        backend_ai = os.path.join(main_repo, "backend", "ai")
    if not os.path.isdir(backend_ai):
        if not args.api:
            sys.exit(f"Error: Backend ai directory not found at {backend_ai}.")

    # The Vulkan llama build (AMD and other cards; Settings -> Graphics card).
    backend_ai_vulkan = os.path.join(source, "backend", "ai-vulkan")
    if not os.path.isdir(backend_ai_vulkan):
        backend_ai_vulkan = os.path.join(main_repo, "backend", "ai-vulkan")
    if not os.path.isfile(os.path.join(backend_ai_vulkan, "llama-server.exe")):
        print(f"[warning] No Vulkan llama build at {backend_ai_vulkan} - AMD cards will not run.")
        backend_ai_vulkan = None

    backend_models = os.path.join(source, "backend", "models")
    if not os.path.isdir(backend_models):
        backend_models = os.path.join(main_repo, "backend", "models")
    if not os.path.isdir(backend_models):
        if not args.api:
            sys.exit(f"Error: Backend models directory not found at {backend_models}.")

    # Resolve the worlds, if any (the first is the active one)
    worlds = list(dict.fromkeys(args.world or []))
    world_srcs = []
    for wid in worlds:
        cand_world = os.path.join(source, "backend", "worlds", wid)
        if not os.path.isdir(cand_world):
            cand_world = os.path.join(main_repo, "backend", "worlds", wid)
        if not os.path.isdir(cand_world):
            sys.exit(f"Error: Specified world '{wid}' not found under backend/worlds/.")
        world_srcs.append((wid, cand_world))
    worlds_label = ", ".join(worlds) + " (first is active)" if worlds else "(none - start screen offers New Game)"
    tutorial_srcs = []
    for tid in dict.fromkeys(args.tutorial or []):
        cand = os.path.join(source, "backend", "tutorials", tid)
        if not os.path.isfile(os.path.join(cand, "world.kuzu")):
            cand = os.path.join(main_repo, "backend", "tutorials", tid)
        if not os.path.isfile(os.path.join(cand, "world.kuzu")):
            sys.exit(f"Error: tutorial '{tid}' not found under backend/tutorials/.")
        if os.path.exists(os.path.join(cand, "world.kuzu.wal")):
            sys.exit(f"Error: tutorial '{tid}' has a WAL - a template must be a closed world.")
        tutorial_srcs.append((tid, cand))
    if tutorial_srcs:
        worlds_label += "; tutorials: " + ", ".join(t for t, _ in tutorial_srcs)

    # 8. Query git-tracked backend files
    try:
        git_res = subprocess.run(
            ["git", "ls-files", "backend"],
            cwd=source,
            capture_output=True,
            text=True,
            check=True
        )
        all_tracked = [line.strip() for line in git_res.stdout.splitlines() if line.strip()]
        tracked_backend_files = [r for r in all_tracked if not _is_dev_backend_file(r)]
    except Exception as e:
        sys.exit(f"Error: Failed to retrieve git-tracked files under backend/: {e}")

    # 9. Tools files
    dist_fixup_src = os.path.join(tools_dir, "dist_fixup.py")
    if not os.path.isfile(dist_fixup_src):
        dist_fixup_src = os.path.join(main_repo, "tools", "dist_fixup.py")

    quit_backend_src = os.path.join(tools_dir, "quit_backend.ps1")
    if not os.path.isfile(quit_backend_src):
        quit_backend_src = os.path.join(main_repo, "tools", "quit_backend.ps1")
    if not os.path.isfile(quit_backend_src):
        quit_backend_src = None

    comfy_ignore = make_comfy_ignore(comfy) if comfy else None

    # The wooden-figure baker (step 8): resolved here so the dry run measures it too.
    mann = os.path.join(source, "spikes", "mannequin")
    if not os.path.isfile(os.path.join(mann, "out", "ship_bake", "poses.json")):
        mann = os.path.join(main_repo, "spikes", "mannequin")
    # Dev-only folders of the spike: the look benches and studios (studio, fitstudio, view,
    # port_check) and the hair A/B renders (out/hair_pairs). The bake worker imports none of
    # them (gamemap, shape2, ship, garments, shipasset and the top-level modules are its kit).
    _MANN_DEV = {"studio", "fitstudio", "view", "port_check"}
    _MANN_OUT_DEV = {"gamemap", "hair_pairs"}

    def _kit_ignore(directory, names):
        ignored = default_ignore(directory, names)
        here = os.path.normcase(os.path.abspath(directory))
        if here == os.path.normcase(os.path.abspath(mann)):
            ignored |= _MANN_DEV & set(names)
        elif here == os.path.normcase(os.path.join(os.path.abspath(mann), "out")):
            ignored |= _MANN_OUT_DEV & set(names)
        return ignored
    anny = args.anny or os.path.join(os.environ.get("USERPROFILE") or os.path.expanduser("~"),
                                     "Documents", "sovereign-envs", "anny")
    anny_ok = os.path.isfile(os.path.join(anny, "Scripts", "python.exe"))
    anny_cache = os.path.join(os.path.dirname(anny), "anny-cache")

    # 10. Measure sizes for dry run or progress reporting
    print("Measuring files to package...")
    extra_root_files = []
    for name in ("LICENSE", "TRADEMARK.md", "THIRD_PARTY_LICENSES.txt", "bug_dropbox.json"):
        cand = os.path.join(source, name)
        if not os.path.isfile(cand) and name == "bug_dropbox.json":
            cand = os.path.join(main_repo, name)
        if os.path.isfile(cand):
            extra_root_files.append((name, cand))
    root_files_bytes = (
        os.path.getsize(template_play)
        + os.path.getsize(template_stop)
        + os.path.getsize(template_readme)
        + sum(os.path.getsize(p) for _, p in extra_root_files)
    )
    root_files_count = 3 + len(extra_root_files)

    py313_bytes, py313_count = scan_tree(py313, make_runtime_ignore(py313))
    py312_bytes, py312_count = scan_tree(py312, make_runtime_ignore(py312)) if py312 else (0, 0)
    dist_bytes, dist_count = scan_tree(dist_dir, default_ignore)

    tools_bytes = os.path.getsize(dist_fixup_src)
    tools_count = 1
    if quit_backend_src:
        tools_bytes += os.path.getsize(quit_backend_src)
        tools_count += 1

    tracked_bytes = 0
    tracked_count = 0
    for rel in tracked_backend_files:
        fpath = os.path.join(source, rel)
        if os.path.isfile(fpath) and not is_link_or_reparse(fpath):
            try:
                tracked_bytes += os.path.getsize(fpath)
                tracked_count += 1
            except OSError:
                pass

    venv_bytes, venv_count = scan_tree(backend_venv, venv_ignore)
    ai_bytes, ai_count = (scan_tree(backend_ai, backend_ai_ignore)
                          if os.path.isdir(backend_ai) else (0, 0))
    if backend_ai_vulkan and not args.api:
        vk_bytes, vk_count = scan_tree(backend_ai_vulkan, backend_ai_ignore)
        ai_bytes += vk_bytes
        ai_count += vk_count
    models_ignore = make_models_ignore(no_gguf=args.no_gguf)
    models_label = "Models (no GGUFs; portrait/face):" if args.no_gguf else "Models (excluding 31B):         "
    model_files = []
    models_bytes = models_count = 0
    if not args.api:
        if not is_link_or_reparse(backend_models) and os.path.exists(backend_models):
            for root, dirs, files in os.walk(backend_models):
                names = dirs + files
                ignored = models_ignore(root, names)
                dirs[:] = [d for d in dirs if d not in ignored]
                for f in sorted(files):
                    if f not in ignored:
                        full_path = os.path.join(root, f)
                        try:
                            sz = os.path.getsize(full_path)
                            rel = os.path.relpath(full_path, backend_models)
                            model_files.append((rel, sz))
                        except OSError:
                            pass
        model_files.sort(key=lambda x: x[0])
        models_bytes = sum(sz for _, sz in model_files)
        models_count = len(model_files)

        models_readme_bytes = os.path.getsize(template_models_readme)
        models_bytes += models_readme_bytes
        models_count += 1
        model_files.append(("PUT_THE_31B_MODEL_HERE.txt", models_readme_bytes))

    world_bytes = 0
    world_count = 0
    for _wid, _src in world_srcs:
        wb, wc = scan_tree(_src, default_ignore)
        world_bytes += wb
        world_count += wc
    if world_srcs:
        # active_world.json is 64 bytes
        world_bytes += 64
        world_count += 1

    for _tid, _src in tutorial_srcs:
        tb, tc = scan_tree(_src, default_ignore)
        world_bytes += tb
        world_count += tc

    kit_bytes, kit_count = scan_tree(mann, _kit_ignore) if os.path.isdir(mann) else (0, 0)
    anny_bytes, anny_count = scan_tree(anny, venv_ignore) if anny_ok else (0, 0)
    if anny_ok and os.path.isdir(anny_cache):
        _cb, _cc = scan_tree(anny_cache, default_ignore)
        anny_bytes += _cb
        anny_count += _cc

    comfy_bytes, comfy_count = scan_tree(comfy, comfy_ignore) if comfy else (0, 0)
    if args.api:
        # Not shipped: no painter, no local model.
        comfy_bytes = comfy_count = py312_bytes = py312_count = 0
        ai_bytes = ai_count = models_bytes = models_count = 0

    total_bytes = (
        root_files_bytes
        + py313_bytes
        + py312_bytes
        + dist_bytes
        + tools_bytes
        + tracked_bytes
        + venv_bytes
        + ai_bytes
        + models_bytes
        + world_bytes
        + comfy_bytes
        + kit_bytes
        + anny_bytes
    )
    total_files = (
        root_files_count
        + py313_count
        + py312_count
        + dist_count
        + tools_count
        + tracked_count
        + venv_count
        + ai_count
        + models_count
        + world_count
        + comfy_count
        + kit_count
        + anny_count
    )

    if args.dry_run:
        print("\n=== Distributable Build Plan (DRY RUN) ===")
        print(f"Edition:           {edition}")
        print(f"Source repository: {source}")
        print(f"Output directory:  {out}")
        print(f"ComfyUI directory: {comfy}")
        print(f"Python 3.13:       {py313}")
        print(f"Python 3.12:       {py312}")
        print(f"World included:    {worlds_label}")
        print("\nPlanned components:")
        print(f"  1. Root launchers and docs:       {format_size(root_files_bytes):>10} ({root_files_count} files)")
        print(f"  2. Runtime Python 3.13:           {format_size(py313_bytes):>10} ({py313_count} files)")
        print(f"  3. Runtime Python 3.12:           {format_size(py312_bytes):>10} ({py312_count} files)")
        print(f"  4. Built Client (game/dist):      {format_size(dist_bytes):>10} ({dist_count} files)")
        print(f"  5. Tools (dist_fixup.py):         {format_size(tools_bytes):>10} ({tools_count} files)")
        print("  6. Backend:")
        print(f"     - Git-tracked files:           {format_size(tracked_bytes):>10} ({tracked_count} files)")
        print(f"     - Virtual environment (.venv): {format_size(venv_bytes):>10} ({venv_count} files)")
        print(f"     - AI binaries and CUDA (ai):   {format_size(ai_bytes):>10} ({ai_count} files)")
        print(f"     - {models_label} {format_size(models_bytes):>10} ({models_count} files)")
        for rel_path, sz in model_files:
            print(f"       * {rel_path}: {format_size(sz)}")
        print(f"     - Worlds and tutorials:        {format_size(world_bytes):>10} ({world_count} files)")
        print(f"  7. ComfyUI runtime and nodes:     {format_size(comfy_bytes):>10} ({comfy_count} files)")
        print(f"  8. Wooden-figure baker kit:       {format_size(kit_bytes):>10} ({kit_count} files, {mann})")
        print(f"     - baker venv + model cache:    {format_size(anny_bytes):>10} ({anny_count} files)"
              + ("" if anny_ok else f"  [warning: no anny venv at {anny} - every soul a wisp]"))
        if not os.path.isfile(os.path.join(mann, "out", "ship_bake", "poses.json")):
            print("     [warning] The bake kit (spikes/mannequin/out/ship_bake) is missing - every soul will stay a wisp.")
        print("  9. Logs directory, VERSION.txt:        0.00 B (empty)")
        print("-" * 55)
        print(f"Total estimated size:               {format_size(total_bytes):>10} across {total_files} files.")
        print("\nDry run complete. No files were copied.")
        return 0

    # 11. Execute packaging
    print("\n=== Creating Project Sovereign Distributable ===")
    print(f"Source repository: {source}")
    print(f"Output directory:  {out}")
    print(f"ComfyUI directory: {comfy}")
    print(f"Python 3.13:       {py313}")
    print(f"Python 3.12:       {py312}")
    print(f"World included:    {worlds_label}")
    print()

    os.makedirs(out, exist_ok=True)

    # 1. Root launchers and docs
    print(f"[1/7] Copying launchers and documentation... ({format_size(root_files_bytes)})")
    shutil.copy2(template_play, os.path.join(out, "Play Sovereign.bat"))
    shutil.copy2(template_stop, os.path.join(out, "Stop Sovereign.bat"))
    shutil.copy2(template_readme, os.path.join(out, "README.txt"))
    for name, src_f in extra_root_files:
        shutil.copy2(src_f, os.path.join(out, name))

    # 2. Runtime Python 3.13
    print(f"[2/7] Copying Python 3.13 runtime... ({format_size(py313_bytes)})")
    shutil.copytree(py313, os.path.join(out, "runtime", "python313"), dirs_exist_ok=True, ignore=make_runtime_ignore(py313))

    # 3. Runtime Python 3.12
    if args.api:
        print("[3/7] Python 3.12 runtime: not needed in the API edition (no ComfyUI)")
    else:
        print(f"[3/7] Copying Python 3.12 runtime... ({format_size(py312_bytes)})")
        shutil.copytree(py312, os.path.join(out, "runtime", "python312"), dirs_exist_ok=True, ignore=make_runtime_ignore(py312))

    # 4. Built Client
    print(f"[4/7] Copying built client (game/dist)... ({format_size(dist_bytes)})")
    shutil.copytree(dist_dir, os.path.join(out, "game", "dist"), dirs_exist_ok=True, ignore=default_ignore)

    # 5. Tools
    print(f"[5/7] Copying tools... ({format_size(tools_bytes)})")
    out_tools = os.path.join(out, "tools")
    os.makedirs(out_tools, exist_ok=True)
    shutil.copy2(dist_fixup_src, os.path.join(out_tools, "dist_fixup.py"))
    # The backend's boot runs this once on any world forged before the romance
    # floor became 18 everywhere (main._bring_world_to_age_floor, user 11-21);
    # without it a shipped game logs a failed pass on every boot and old worlds
    # keep their 16- and 17-year-old couples.
    shutil.copy2(os.path.join(os.path.dirname(dist_fixup_src), "api_age_floor.py"),
                 os.path.join(out_tools, "api_age_floor.py"))
    if quit_backend_src:
        shutil.copy2(quit_backend_src, os.path.join(out_tools, "quit_backend.ps1"))

    # 6. Backend
    print("[6/7] Copying backend...")
    out_backend = os.path.join(out, "backend")
    os.makedirs(out_backend, exist_ok=True)

    print(f"      - Git-tracked backend files... ({format_size(tracked_bytes)})")
    for rel in tracked_backend_files:
        src_path = os.path.normpath(os.path.join(source, rel))
        dst_path = os.path.normpath(os.path.join(out, rel))
        if os.path.isfile(src_path) and not is_link_or_reparse(src_path):
            os.makedirs(os.path.dirname(dst_path), exist_ok=True)
            shutil.copy2(src_path, dst_path)

    print(f"      - Backend virtual environment (.venv)... ({format_size(venv_bytes)})")
    shutil.copytree(backend_venv, os.path.join(out_backend, ".venv"), dirs_exist_ok=True, ignore=venv_ignore)

    if args.api:
        print("      - No llama builds or models: the API edition's model is Claude (claude_bridge.py)")
    else:
        print(f"      - Backend AI binaries and CUDA dlls (ai)... ({format_size(ai_bytes)})")
        shutil.copytree(backend_ai, os.path.join(out_backend, "ai"), dirs_exist_ok=True, ignore=backend_ai_ignore)
        if backend_ai_vulkan:
            print("      - Backend AI binaries, Vulkan build (ai-vulkan)...")
            shutil.copytree(backend_ai_vulkan, os.path.join(out_backend, "ai-vulkan"), dirs_exist_ok=True, ignore=backend_ai_ignore)

        print(f"      - Backend {models_label.strip()} ({format_size(models_bytes)})")
        out_models = os.path.join(out_backend, "models")
        shutil.copytree(backend_models, out_models, dirs_exist_ok=True, ignore=models_ignore)
        shutil.copy2(template_models_readme, os.path.join(out_models, "PUT_THE_31B_MODEL_HERE.txt"))

    out_worlds = os.path.join(out_backend, "worlds")
    os.makedirs(out_worlds, exist_ok=True)
    def _age_floor(world_dir, label):
        """The API edition's romance floor is 18 (db/ages.ROMANCE_MIN): no
        shipped wife, husband, concubine or lover may be younger. Run with the
        backend's own Python - it opens the world with kuzu."""
        venv_py = os.path.join(backend_venv, "Scripts", "python.exe")
        r = subprocess.run([venv_py, os.path.join(tools_dir, "api_age_floor.py"),
                            "--world-dir", world_dir], capture_output=True, text=True)
        for line in (r.stdout or "").splitlines():
            if line.startswith("[age-floor]") or "mother" in line:
                print(f"        {line.strip()}")
        if r.returncode != 0:
            sys.exit(f"Error: api_age_floor failed on {label}:\n{r.stderr[-2000:]}")

    for tid, src in tutorial_srcs:
        print(f"      - Copying tutorial template '{tid}'...")
        dst_t = os.path.join(out_backend, "tutorials", tid)
        shutil.copytree(src, dst_t, dirs_exist_ok=True, ignore=default_ignore)
        if args.api:
            _age_floor(dst_t, tid)
    for wid, src in world_srcs:
        print(f"      - Copying world '{wid}'...")
        shutil.copytree(src, os.path.join(out_worlds, wid), dirs_exist_ok=True, ignore=default_ignore)
        # A shipped world opens on the new-game chronicle (worlds_api.INTRO_MARKER):
        # the forge's own "fresh" flag lives in the builder's browser, not the world.
        open(os.path.join(out_worlds, wid, "intro_pending"), "w").close()
        if args.api:
            _age_floor(os.path.join(out_worlds, wid), wid)
    if world_srcs:
        active_world_data = {
            "world_id": world_srcs[0][0],
            "pending_op": None
        }
        with open(os.path.join(out_worlds, "active_world.json"), "w", encoding="utf-8") as f:
            json.dump(active_world_data, f, indent=2)
    else:
        print("      - Creating clean worlds directory (no world pre-selected)...")

    # 7. ComfyUI
    if args.api:
        print("[7/7] ComfyUI: not shipped in the API edition (no painter)")
        _write_api_launcher(template_play, os.path.join(out, "Play Sovereign.bat"))
    else:
        print(f"[7/7] Copying ComfyUI... ({format_size(comfy_bytes)})")
        out_comfy = os.path.join(out, "ComfyUI")
        shutil.copytree(comfy, out_comfy, dirs_exist_ok=True, ignore=comfy_ignore)
        # Ensure empty directories exist
        for sub in ("output", "temp", "user", "input"):
            os.makedirs(os.path.join(out_comfy, sub), exist_ok=True)

    # 8. The wooden figures (db/body_bake.py): the bake worker and its kit at
    # spikes/mannequin (the path body_bake resolves beside backend/), and its own
    # Python 3.13 venv (anny, CPU torch) at runtime/anny, which the launcher
    # names in SOVEREIGN_ANNY_PY and dist_fixup repoints. Without either,
    # body_bake.enabled() is False and EVERY soul stays a wisp - even the
    # figures a tutorial template ships baked (dist-7, user 11-22).
    print("[8] Copying the wooden-figure baker...")
    # The WHOLE folder, not git's list: the bake kit the worker reads at start
    # (out/ship_bake: poses.json, body_neutral.glb, garment bindings, solve cache;
    # out/ship/ship_op.npz - ~25 MB) is git-IGNORED, and without it every worker
    # dies at bake_worker.py's poses.json copy (dist-7 smoke, 11-22). out/gamemap is
    # the dev bench's untracked output.
    # (mann and _kit_ignore are resolved before the measuring, above)
    shutil.copytree(mann, os.path.join(out, "spikes", "mannequin"), dirs_exist_ok=True, ignore=_kit_ignore)
    k_bytes, k_count = scan_tree(os.path.join(out, "spikes", "mannequin"))
    print(f"      - bake worker and kit: {format_size(k_bytes)} ({k_count} files, spikes/mannequin)")
    if not os.path.isfile(os.path.join(out, "spikes", "mannequin", "out", "ship_bake", "poses.json")):
        print("[warning] The bake kit (spikes/mannequin/out/ship_bake) is missing - every soul will stay a wisp.")
    if anny_ok:
        a_bytes, a_count = scan_tree(anny, venv_ignore)
        shutil.copytree(anny, os.path.join(out, "runtime", "anny"), dirs_exist_ok=True, ignore=venv_ignore)
        print(f"      - figure baker venv (anny): {format_size(a_bytes)} ({a_count} files)")
        # Its built model cache, shipped so no player's workers race to build it
        # cold (body_bake sets ANNY_CACHE_DIR to runtime/anny-cache beside the venv).
        cache = os.path.join(os.path.dirname(anny), "anny-cache")
        if os.path.isdir(cache):
            c_bytes, c_count = scan_tree(cache, default_ignore)
            shutil.copytree(cache, os.path.join(out, "runtime", "anny-cache"),
                            dirs_exist_ok=True, ignore=default_ignore)
            print(f"      - body model cache (anny-cache): {format_size(c_bytes)} ({c_count} files)")
        else:
            print(f"[warning] No anny-cache beside {anny} - the first figures are slow to start.")
    else:
        print(f"[warning] No anny venv at {anny} - every soul will stay a wisp in this build.")

    # Empty logs directory
    os.makedirs(os.path.join(out, "logs"), exist_ok=True)

    # VERSION.txt (11-22): which build a bug report came from.
    try:
        import datetime as _dt
        def _git(*a):
            r = subprocess.run(["git", *a], cwd=source, capture_output=True, text=True)
            return (r.stdout or "").strip() or "?"
        lines = [f"Project Sovereign distributable",
                 f"built:   {_dt.datetime.now():%Y-%m-%d %H:%M}",
                 f"code:    {_git('rev-parse', '--short', 'HEAD')} ({_git('rev-parse', '--abbrev-ref', 'HEAD')})",
                 f"edition: {edition}",
                 f"client:  game/dist built {_dt.datetime.fromtimestamp(os.path.getmtime(dist_index)):%Y-%m-%d %H:%M}"]
        for tid, src in tutorial_srcs:
            meta = {}
            try:
                with open(os.path.join(src, "meta.json"), encoding="utf-8") as f:
                    meta = json.load(f)
            except Exception:
                pass
            lines.append(f"tutorial {tid}: {meta.get('name', tid)}, forged {meta.get('created_at', '?')}")
        with open(os.path.join(out, "VERSION.txt"), "w", encoding="utf-8", newline="\r\n") as f:
            f.write("\n".join(lines) + "\n")
        print("      - VERSION.txt: " + lines[2])
    except Exception as e:
        print(f"[warning] VERSION.txt not written: {e}")

    print("-" * 55)
    print(f"Build completed successfully! Total size: {format_size(total_bytes)} ({total_files} files).")
    print(f"Package location: {out}")
    print("To ship it as ONE file (copies far faster than ~30,000 small ones): smoke-test and "
          "clean it, then: tools/zip_dist.py --dist <out> --zip <file>.zip")
    return 0


if __name__ == "__main__":
    sys.exit(main())
