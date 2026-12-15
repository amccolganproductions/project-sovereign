"""
The painters — turning a soul's body sheet into a face on disk.

THE GPU CONTRACT
----------------
The dialogue model and the image model NEVER share the card. gemma-4 26B holds
~20 GB at `performance`; Z-Image-Turbo needs ~10 GB (INT8 weights ~6 GB + a
Qwen-3-4B encoder ~4 GB — far lighter than ERNIE's ~15 GB transformer, which it
replaced). Even so, running both at once leaves no safe headroom on a 32 GB card
once ComfyUI's overhead and sampling activations are counted, and nothing else in
the codebase arbitrates the GPU.

So they take turns — but the cost of a turn is the RELOAD, not the paint.
Stopping llama-server is instant, but it has no unload API: it must be killed,
and coming back takes 30-90 s (which is why main.py boots it on a daemon thread).
Z-Image-Turbo paints in ~6 s. Therefore:

    NEVER take a turn for a single portrait. Pay the reload once, per BATCH.

There are exactly two moments where a batch is free:

  * end of world-gen — enrichment is done, so nothing else wants the LLM;
  * on SLEEP — the player skips 480 minutes (deed_engine.py) and nobody talks to
    a sleeping lord.

And on a night where the player met nobody, the queue is empty and this module
does NOTHING AT ALL: no swap, no reload, no cost.

WHO GETS A FACE
---------------
Only souls the player has actually MET (HAS_MET), plus the player. A portrait is
your memory of a face — you cannot have one of a stranger. Kin and the council
are seeded with HAS_MET at world-birth, so the one rule also pre-paints the
intro cast; there is no second rule for them.
"""
import base64
import io
import json
import os
import shutil
import subprocess
import threading
import time

import httpx
from PIL import Image, ImageOps

from db import portrait as portrait_mod
from db import world_paths

COMFY_URL = "http://127.0.0.1:8188"


def _find_comfy_dir():
    """ComfyUI lives beside the real repo checkout (the path the ComfyUI
    desktop app also uses) — but a git worktree nests one level deeper, at
    <repo>/.claude/worktrees/<name>, so the naive "one dir up" math lands
    inside .claude/worktrees/ instead. Climb back out of that nesting
    first so every worktree finds the same, single ComfyUI install."""
    if os.environ.get("SOVEREIGN_COMFY_DIR"):
        return os.environ["SOVEREIGN_COMFY_DIR"]
    root = world_paths.REPO_DIR
    marker = os.path.join(".claude", "worktrees") + os.sep
    idx = (root + os.sep).find(marker)
    if idx != -1:
        root = root[:idx].rstrip(os.sep)
    return os.path.join(os.path.dirname(root), "ComfyUI")


COMFY_DIR = _find_comfy_dir()

_conn = None
_stop_llama = None          # injected by main.py — this module must not import it
_start_llama = None
_comfy_process = None
_prewarm_thread = None      # world-gen boots the painter early; see prewarm()


# THE PAINTER DIES WITH WHOEVER STARTED IT (Windows). ComfyUI's venv python.exe
# is a launcher that runs the real interpreter as its child, and stop_comfy only
# runs on a CLEAN exit. When the spawner was killed instead — a forge that hit
# the probe runner's timeout, a crash, a hard kill — the painter was left behind
# holding the card's VRAM, orphaned (2026-09-28, twice). Every ComfyUI we spawn
# is put in a job object whose one handle this process holds, with
# KILL_ON_JOB_CLOSE: when this process ends, however it ends, Windows closes the
# handle and takes the painter down with it. The launcher's own child inherits
# the job (and the launcher kills it on close besides), so the whole tree goes.
_comfy_job = None


def _bind_to_this_process(proc):
    """Best-effort: a failure leaves the old behaviour (stop_comfy on exit)."""
    global _comfy_job
    if os.name != "nt":
        return
    try:
        import ctypes
        from ctypes import wintypes
        k32 = ctypes.WinDLL("kernel32", use_last_error=True)
        k32.CreateJobObjectW.restype = wintypes.HANDLE
        k32.CreateJobObjectW.argtypes = [ctypes.c_void_p, wintypes.LPCWSTR]
        k32.SetInformationJobObject.argtypes = [
            wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p, wintypes.DWORD]
        k32.AssignProcessToJobObject.argtypes = [wintypes.HANDLE, wintypes.HANDLE]

        class _IoCounters(ctypes.Structure):
            _fields_ = [(n, ctypes.c_ulonglong) for n in (
                "ReadOperationCount", "WriteOperationCount", "OtherOperationCount",
                "ReadTransferCount", "WriteTransferCount", "OtherTransferCount")]

        class _BasicLimits(ctypes.Structure):
            _fields_ = [("PerProcessUserTimeLimit", ctypes.c_longlong),
                        ("PerJobUserTimeLimit", ctypes.c_longlong),
                        ("LimitFlags", wintypes.DWORD),
                        ("MinimumWorkingSetSize", ctypes.c_size_t),
                        ("MaximumWorkingSetSize", ctypes.c_size_t),
                        ("ActiveProcessLimit", wintypes.DWORD),
                        ("Affinity", ctypes.c_size_t),
                        ("PriorityClass", wintypes.DWORD),
                        ("SchedulingClass", wintypes.DWORD)]

        class _ExtLimits(ctypes.Structure):
            _fields_ = [("BasicLimitInformation", _BasicLimits),
                        ("IoInfo", _IoCounters),
                        ("ProcessMemoryLimit", ctypes.c_size_t),
                        ("JobMemoryLimit", ctypes.c_size_t),
                        ("PeakProcessMemoryUsed", ctypes.c_size_t),
                        ("PeakJobMemoryUsed", ctypes.c_size_t)]

        if _comfy_job is None:
            job = k32.CreateJobObjectW(None, None)
            if not job:
                raise ctypes.WinError(ctypes.get_last_error())
            info = _ExtLimits()
            info.BasicLimitInformation.LimitFlags = 0x2000  # KILL_ON_JOB_CLOSE
            if not k32.SetInformationJobObject(job, 9, ctypes.byref(info),
                                               ctypes.sizeof(info)):
                raise ctypes.WinError(ctypes.get_last_error())
            _comfy_job = job        # never closed: its closing IS the kill
        if not k32.AssignProcessToJobObject(_comfy_job, int(proc._handle)):
            raise ctypes.WinError(ctypes.get_last_error())
    except Exception as e:
        print(f"[portraits] painter not bound to this process ({e}) — "
              "it is stopped on a clean exit only")

_lock = threading.RLock()
_state = {"painting": False, "done": 0, "total": 0, "error": None}


_low_vram = False       # set by configure from the resolved perf mode; on a
                        # low-VRAM machine portraits default OFF (the GPU has none
                        # to spare for a model swap), but the toggle can still turn
                        # them on.


def configure(conn, stop_llama=None, start_llama=None, low_vram=False):
    """main.py hands us the graph, the two levers on the dialogue model, and
    whether this machine is short on VRAM. Injected rather than imported: main.py
    owns llama_process, and importing it from here would be a cycle."""
    global _conn, _stop_llama, _start_llama, _low_vram
    _conn = conn
    _stop_llama, _start_llama = stop_llama, start_llama
    _low_vram = bool(low_vram)
    ensure_column(conn)         # idempotent; main.py also calls it pre-seeding
    machine_enabled(refresh=True)


def low_vram():
    return _low_vram


# ---------------------------------------------------------------------------
# the worklist — a JSON blob on GameState (the outfit_store pattern)
# ---------------------------------------------------------------------------

def ensure_column(conn):
    # portrait_queue: the worklist. portrait_rerolls: cid -> how many times the
    # player has discarded this face (each bump = a fresh seed, see paint()).
    for col in ("portrait_queue", "portrait_rerolls"):
        try:
            conn.execute(f"ALTER TABLE GameState ADD {col} STRING DEFAULT ''")
            print(f"Added GameState.{col} column.")
        except Exception:
            pass


def _load_queue(conn):
    try:
        res = conn.execute("MATCH (g:GameState) RETURN g.portrait_queue")
        if res.has_next():
            raw = res.get_next()[0]
            q = json.loads(raw) if raw else []
            return [c for c in q if isinstance(c, str)]
    except Exception:
        pass
    return []


def _save_queue(conn, q):
    try:
        conn.execute("MATCH (g:GameState) SET g.portrait_queue = $q",
                     {"q": json.dumps(q)})
    except Exception:
        pass


def _load_rerolls(conn):
    try:
        res = conn.execute("MATCH (g:GameState) RETURN g.portrait_rerolls")
        if res.has_next():
            raw = res.get_next()[0]
            d = json.loads(raw) if raw else {}
            return d if isinstance(d, dict) else {}
    except Exception:
        pass
    return {}


def _save_rerolls(conn, d):
    try:
        conn.execute("MATCH (g:GameState) SET g.portrait_rerolls = $r",
                     {"r": json.dumps(d)})
    except Exception:
        pass


def _reroll_count(conn, cid):
    try:
        return int(_load_rerolls(conn).get(cid, 0))
    except Exception:
        return 0


# ---------------------------------------------------------------------------
# who, and whether at all
# ---------------------------------------------------------------------------

def _flag(conn, name, default=True):
    try:
        res = conn.execute(f"MATCH (g:GameState) RETURN g.{name}")
        if res.has_next():
            v = res.get_next()[0]
            if v is not None:
                return bool(v)
    except Exception:
        pass
    return default


_machine_on = None          # cached: ensure_has_met is a HOT path (NPCs meet NPCs
                            # all through the idle pump) and must not stat a file.


def machine_enabled(refresh=False):
    """The Settings toggle, machine-wide (worlds/machine_settings.json). The
    DEFAULT (before the player ever touches the toggle) is on — unless this is a
    low-VRAM machine, where it defaults OFF. An explicit setting always wins."""
    global _machine_on
    if _machine_on is None or refresh:
        from world_manager import _read_json
        import llama_launch
        data = _read_json(llama_launch.machine_settings_path()) or {}
        # Under Vulkan (or an API install with no ComfyUI) the low-VRAM default
        # (OFF, to spare a GPU swap) does not apply: nothing is ever painted
        # there, and the faces a shipped world already carries must still SHOW.
        # NanoGPT paints on its servers, so the card is never in play either.
        _machine_on = bool(data.get("portraits", (not _low_vram)
                                    or painter_kind() != "comfy"))
    return _machine_on


def comfy_installed():
    return (os.path.exists(os.path.join(COMFY_DIR, "main.py"))
            and os.path.exists(os.path.join(COMFY_DIR, ".venv", "Scripts", "python.exe")))


def painter_kind():
    """Who paints a face on this machine: 'nanogpt' | 'comfy' | 'none'.
    nanogpt: the NanoGPT provider with its key stored (its images API, no card).
    comfy: local ComfyUI (a CUDA torch, so never on the Vulkan build) - whichever
    dialogue provider is chosen, so Claude on a full install still paints; under a
    cloud provider it must really be installed (a local install is assumed to have
    it, exactly as before). none: nothing paints - faces already on disk still show."""
    import llama_launch
    import llm_providers
    prov = llama_launch.llm_provider()
    if prov == "nanogpt" and llm_providers.read_key("nanogpt"):
        return "nanogpt"
    if llama_launch.read_gpu_backend() == "vulkan":
        return "none"
    return "comfy" if (prov == "local" or comfy_installed()) else "none"


def gpu_blocks_painting(refresh=False):
    """True when nothing can paint here (painter_kind() == 'none'): the Vulkan
    (AMD) build, whose ComfyUI is a CUDA torch, or an API install without
    ComfyUI. It stops the PAINTER only - faces already on disk are still shown
    (the bundled tutorial worlds)."""
    return painter_kind() == "none"


def can_paint(refresh=False):
    """The painter may run now: the toggle is on AND the build is CUDA."""
    on = machine_enabled(refresh=refresh)
    return on and not gpu_blocks_painting()


def enabled(conn):
    """Effective = the world was forged with portraits AND the machine wants them.
    Off ⇒ nothing queues and nothing paints: the painter costs exactly zero.
    Faces ALREADY painted still show (state_of, the image route - user 11-23).
    A probe / live-smoke server (SOVEREIGN_PROBE=1, set by scenario_harness) never paints:
    the sleep handoff (2b052753) started the drain inside plot_keep_live_probe's server, the
    drain holds world maintenance, and every later pulse answered 503 until the run died.
    SOVEREIGN_NO_PORTRAITS=1 turns them off by hand."""
    if os.environ.get("SOVEREIGN_PROBE") == "1" or os.environ.get("SOVEREIGN_NO_PORTRAITS") == "1":
        return False
    return machine_enabled() and _flag(conn, "portraits", True)


def _player_id(conn):
    res = conn.execute("MATCH (c:Character) WHERE 'Player' IN c.roles RETURN c.id")
    return res.get_next()[0] if res.has_next() else None


def has_met(conn, cid):
    """Met in the world's eyes — or sworn to him.

    The lord's KIN carry HAS_MET from birth. His COUNCIL does not: nothing in
    world-gen ever marks a man as having met his own steward, so a bare HAS_MET
    gate left his own officers faceless in their dossiers while the forge had
    already painted them. A man has met his own chancellor. `council_of` is the
    same rule the forge itself uses to choose the intro cast.
    """
    pid = _player_id(conn)
    if not pid or pid == cid:
        return True
    try:
        # The dead are never painted: a soul gone before the story begins
        # (custom-family dead parents) or fallen since never rosters, and the
        # forge must not spend a GPU turn on the face. Guarded separately —
        # is_dead is a lazy column on never-booted worlds.
        res = conn.execute(
            "MATCH (c:Character) WHERE c.id = $c "
            "AND coalesce(c.is_dead, false) = true RETURN 1 LIMIT 1", {"c": cid})
        if res.has_next():
            return False
    except Exception:
        pass
    try:
        res = conn.execute(
            "MATCH (p:Character)-[:HAS_MET]-(c:Character) "
            "WHERE p.id = $p AND c.id = $c RETURN 1 LIMIT 1", {"p": pid, "c": cid})
        if res.has_next():
            return True
        res = conn.execute(
            "MATCH (c:Character) WHERE c.id = $c AND c.council_of = $p RETURN 1 LIMIT 1",
            {"c": cid, "p": pid})
        return res.has_next()
    except Exception:
        return False


def face_known(conn, cid):
    """May the player SEE this soul's painted face? The player, anyone he has
    met, anyone sworn to his council - has_met's rule WITHOUT its dead check (a
    dead mother keeps the face he knew). The image route gates on this: a
    tutorial template paints souls ahead of meeting (db/template_cast, user
    11-21), and the street/room menus, pips and family tree ask for any face
    on disk - a face must still wait for the meeting (user rule 10-23).

    THE DEAD KEEP THEIR FACES (Neon 11-22): only met souls are ever painted, so
    a dead soul's face was known to some lord of the house - an heir must not
    lose his grandfather's portrait on the family tree at the succession.
    Per image request: the player id is cached for a few seconds (it changes
    only at a world switch or succession) and one row read decides most asks."""
    try:
        pid = _player_id_cached(conn)
        if not pid or pid == cid:
            return True
        res = conn.execute(
            "MATCH (c:Character) WHERE c.id = $c "
            "RETURN coalesce(c.is_dead, false), c.council_of", {"c": cid})
        if not res.has_next():
            return True
        dead, council = res.get_next()
        if dead or council == pid:
            return True
        res = conn.execute(
            "MATCH (p:Character)-[:HAS_MET]-(c:Character) "
            "WHERE p.id = $p AND c.id = $c RETURN 1 LIMIT 1", {"p": pid, "c": cid})
        return res.has_next()
    except Exception:
        return True     # never blank a face on a read error


_PID_CACHE = {"conn": None, "pid": None, "at": 0.0}


def _player_id_cached(conn, ttl=5.0):
    now = time.monotonic()
    c = _PID_CACHE
    if c["conn"] is conn and now - c["at"] < ttl:
        return c["pid"]
    pid = _player_id(conn)
    c.update(conn=conn, pid=pid, at=now)
    return pid


def may_paint(conn, cid):
    """One rule: the player, anyone he has met, and anyone sworn to his council."""
    return bool(enabled(conn) and has_met(conn, cid))


# ---------------------------------------------------------------------------
# paths — existence IS the cache (the tier3 contract)
# ---------------------------------------------------------------------------

def portrait_path(cid):
    return os.path.join(world_paths.portraits_dir(), f"{cid}.png")


def avatar_path(cid):
    return os.path.join(world_paths.portraits_dir(), f"{cid}_avatar.png")


# The likeness a reroll replaced — kept so the player can compare and choose
# (keep_portrait), not deleted. Overwritten by the next reroll.
def prev_portrait_path(cid):
    return os.path.join(world_paths.portraits_dir(), f"{cid}_prev.png")


def prev_avatar_path(cid):
    return os.path.join(world_paths.portraits_dir(), f"{cid}_prev_avatar.png")


def is_painted(cid):
    return os.path.exists(avatar_path(cid))


def state_of(conn, cid):
    """What the dossier says about this face.

    A FACE ALREADY PAINTED ALWAYS SHOWS to one who knows it (user, 2026-11-23:
    "if a model has portraits, those portraits should show. Fair enough if no new
    ones get generated, but the ones already done should show"). The Settings
    toggle, a low-VRAM machine's default and a world forged without portraits
    stop the PAINTER only - otherwise a tutorial's pre-painted faces, made so a
    weak PC has portraits for free, would vanish on exactly the PCs they are for.
    The same rule as the image route (face_known). Only 'queued' and 'painting',
    which promise a face to come, follow may_paint."""
    if is_painted(cid) and face_known(conn, cid):
        return "ready"
    if not may_paint(conn, cid):
        return "none"
    if is_painted(cid):
        return "ready"
    if gpu_blocks_painting():
        return "none"                   # Vulkan: no face is coming, say nothing
    with _lock:
        if _state["painting"]:
            return "painting"
    return "queued" if cid in _load_queue(conn) else "none"


def enqueue(conn, cid):
    """Called wherever HAS_MET forms. Idempotent, and ordered cheapest-check-first
    because ensure_has_met is HOT — NPCs meet each other all through the idle
    pump, and the overwhelmingly common answer is 'no'."""
    if not cid or not machine_enabled():
        return False
    if is_painted(cid):                 # one os.path.exists
        return False
    if not may_paint(conn, cid):        # only now touch the graph
        return False
    q = _load_queue(conn)
    if cid in q:
        return False
    q.append(cid)
    _save_queue(conn, q)
    return True


def enqueue_many(conn, cids):
    """enqueue() for many souls, in order, with may_paint's questions asked
    once for the lot instead of five times per soul (a freshly staffed keep
    queues a couple of thousand). Each soul's decision is enqueue's own:
    machine toggle, already painted, the world flag, then has_met — the
    player himself, never the dead, anyone he has met, anyone on his
    council — and the queue itself read once and written once. Returns how
    many were queued."""
    cids = [c for c in dict.fromkeys(cids or ()) if c]
    if not cids or not machine_enabled():
        return 0
    todo = [c for c in cids if not is_painted(c)]
    if not todo or not enabled(conn):
        return 0
    pid = _player_id(conn)
    ok = {}
    if not pid:
        ok = {c: True for c in todo}
    else:
        dead = set()
        try:
            res = conn.execute(
                "MATCH (c:Character) WHERE c.id IN $ids "
                "AND coalesce(c.is_dead, false) = true RETURN c.id", {"ids": todo})
            while res.has_next():
                dead.add(res.get_next()[0])
        except Exception:
            pass
        try:
            known = set()
            res = conn.execute(
                "MATCH (p:Character)-[:HAS_MET]-(c:Character) "
                "WHERE p.id = $p AND c.id IN $ids RETURN DISTINCT c.id",
                {"p": pid, "ids": todo})
            while res.has_next():
                known.add(res.get_next()[0])
            res = conn.execute(
                "MATCH (c:Character) WHERE c.id IN $ids AND c.council_of = $p "
                "RETURN c.id", {"ids": todo, "p": pid})
            while res.has_next():
                known.add(res.get_next()[0])
        except Exception:
            known = None      # has_met answers False on a failed read
        for c in todo:
            if c == pid:
                ok[c] = True
            elif c in dead:
                ok[c] = False
            else:
                ok[c] = bool(known) and c in known
    q = _load_queue(conn)
    have = set(q)
    added = 0
    for c in todo:
        if ok.get(c) and c not in have:
            q.append(c)
            have.add(c)
            added += 1
    if added:
        _save_queue(conn, q)
    return added


def reroll(conn, cid):
    """The dossier's reroll button. Set this soul's face aside and mark them for
    a fresh one — a new, unique seed (variant-bumped) that leaves the dynasty.
    The old PNGs are ARCHIVED to the _prev paths (not deleted) so the player can
    compare the two likenesses and keep either (keep_portrait); with the current
    paths empty, is_painted() is False and the drain repaints. A repaint costs a
    model swap, so it rides the same drain as paint-now, never its own."""
    if not cid or not may_paint(conn, cid):
        return False
    # A face that was never painted is a FIRST paint, not a reroll: nothing to
    # archive, and the seed must NOT bump (the dynasty seed stands, so the face
    # the player summons now is the same face the sleep-drain would have given).
    if is_painted(cid):
        d = _load_rerolls(conn)
        d[cid] = int(d.get(cid, 0)) + 1
        _save_rerolls(conn, d)
        for cur, prev in ((portrait_path(cid), prev_portrait_path(cid)),
                          (avatar_path(cid), prev_avatar_path(cid))):
            try:
                os.replace(cur, prev)      # overwrites any stale _prev
            except OSError:
                pass
    # The reroll has TAKEN EFFECT (seed bumped, likeness archived) whatever
    # enqueue says — it returns False for a soul already awaiting the painters,
    # which is a fine state to reroll from, not a failure.
    enqueue(conn, cid)
    return True


def keep_portrait(conn, cid, keep):
    """Settle a reroll: 'new' discards the archived likeness; 'old' restores it —
    files moved back AND the reroll count stepped back down, so the seed matches
    the face on disk again (a future repaint would regenerate the SAME old face,
    seeds being deterministic)."""
    pairs = ((prev_portrait_path(cid), portrait_path(cid)),
             (prev_avatar_path(cid), avatar_path(cid)))
    if keep == "old":
        restored = False
        for prev, cur in pairs:
            try:
                os.replace(prev, cur)
                restored = True
            except OSError:
                pass
        if restored:
            d = _load_rerolls(conn)
            n = int(d.get(cid, 0))
            if n > 1:
                d[cid] = n - 1
            else:
                d.pop(cid, None)
            _save_rerolls(conn, d)
        return restored
    # keep == "new": the archive has served its purpose.
    for prev, _cur in pairs:
        try:
            os.remove(prev)
        except OSError:
            pass
    return True


def pending(conn):
    return [c for c in _load_queue(conn) if not is_painted(c)]


def status(conn=None):
    with _lock:
        s = dict(_state)
    if conn is not None and not s["painting"]:
        s["queued"] = len(pending(conn))
    return s


# ---------------------------------------------------------------------------
# ComfyUI, as a managed subprocess (the start_ai_server pattern)
# ---------------------------------------------------------------------------

def _comfy_ready(timeout=180.0):
    deadline = time.time() + timeout
    while time.time() < deadline:
        if _comfy_process is not None and _comfy_process.poll() is not None:
            return False                      # died on the way up
        try:
            if httpx.get(f"{COMFY_URL}/system_stats", timeout=3.0).status_code == 200:
                return True
        except Exception:
            time.sleep(1.5)
    return False


def start_comfy():
    """Get a ComfyUI up, waiting out any prewarm already on its way.

    The join is the whole point: prewarm() and this function both spawn onto
    port 8188, and _spawn_comfy's "someone already has one up" probe only sees
    a server that has finished booting. Race them and a SECOND ComfyUI lands on
    a taken port, dies, and takes the paint pass down with it.
    """
    global _prewarm_thread
    t, _prewarm_thread = _prewarm_thread, None
    if t is not None:
        t.join()
    return _spawn_comfy()


def prewarm():
    """Start the painter's process NOW, on a background thread.

    ComfyUI's boot — python, torch, the custom-node scan — is ~20 s of a
    ~200 s genesis, and it wants no GPU at all: no checkpoint is loaded until a
    prompt arrives. So world-gen pays that cost DURING injection and the
    chronicle, while llama is still resident and still working, instead of
    afterwards in dead air. What briefly coexists with the dialogue model is a
    CUDA context, not a second model — the GPU contract at the top of this file
    is untouched.

    Best-effort in every direction: a failed prewarm leaves paint_cast to cold
    start exactly as it always did. There is no path here that loses a face.
    """
    global _prewarm_thread
    if (_prewarm_thread is not None or not can_paint(refresh=True)
            or painter_kind() != "comfy"):
        return          # NanoGPT paints over the network: no ComfyUI to wake

    def _run():
        try:
            if not _spawn_comfy():
                print("[portraits] prewarm: the painter would not wake — "
                      "the paint pass will start one itself")
        except Exception as e:
            print(f"[portraits] prewarm skipped: {e}")

    _prewarm_thread = threading.Thread(target=_run, name="comfy-prewarm",
                                       daemon=True)
    _prewarm_thread.start()


def release_prewarm():
    """Hand back a painter nobody turned out to need — portraits off, no intro
    cast, or every face already on disk. Without this the prewarmed ComfyUI
    would sit on the card until the gen child exits."""
    global _prewarm_thread
    t, _prewarm_thread = _prewarm_thread, None
    if t is None:
        return
    t.join()
    stop_comfy()


def _spawn_comfy():
    """Spawn ComfyUI only for a drain. It must NOT be resident while the game is
    played — it would be holding the VRAM the dialogue model needs."""
    global _comfy_process
    try:                                       # someone already has one up
        if httpx.get(f"{COMFY_URL}/system_stats", timeout=2.0).status_code == 200:
            return True
    except Exception:
        pass
    py = os.path.join(COMFY_DIR, ".venv", "Scripts", "python.exe")
    main_py = os.path.join(COMFY_DIR, "main.py")
    if not os.path.exists(py) or not os.path.exists(main_py):
        print(f"[portraits] no ComfyUI at {COMFY_DIR} — cannot paint")
        return False
    log = open(os.path.join(world_paths.BACKEND_DIR, "comfy_log.txt"), "w",
               encoding="utf-8")
    env = {**os.environ, "PYTHONIOENCODING": "utf-8"}
    _comfy_process = subprocess.Popen(
        [py, "-u", main_py, "--listen", "127.0.0.1", "--port", "8188",
         "--disable-auto-launch", "--preview-method", "none"],
        stdout=log, stderr=log, cwd=COMFY_DIR, env=env)
    _bind_to_this_process(_comfy_process)
    return _comfy_ready()


def stop_comfy():
    global _comfy_process
    try:
        httpx.post(f"{COMFY_URL}/free",
                   json={"unload_models": True, "free_memory": True}, timeout=10.0)
    except Exception:
        pass
    if _comfy_process:
        try:
            _comfy_process.terminate()
            _comfy_process.wait(timeout=15)
        except Exception:
            pass
        _comfy_process = None


def _render(spec, seed, timeout=300):
    # Z-Image-Turbo at CFG 1 — guidance OFF, and deliberately so. It went to 2.5
    # on 2026-09-08 (5c1dfa7) for the same-face fix, and came straight back: at
    # 2.5 every face painted a notch too contrasty for the player's eye, and each
    # paint doubled (~13 s instead of ~7, measured in comfy_log.txt — guidance
    # runs the transformer twice a step), which put ~90 s on a fourteen-face
    # forge. The part of that commit that actually fixed the same-face was the
    # beauty word demoted out of the opening noun phrase (portrait.compose); CFG
    # alone "changes nothing but contrast", by its own measurement. The negative
    # is still passed — inert at CFG 1, but the graph accepts it and a future
    # guidance experiment should not have to re-plumb it.
    graph, save = portrait_mod.graph_zimage(spec, seed, steps=8, cfg=1.0,
                                            negative=spec.negative())
    r = httpx.post(f"{COMFY_URL}/prompt", json={"prompt": graph}, timeout=30.0)
    if r.status_code != 200:
        raise RuntimeError(f"/prompt {r.status_code}: {r.text[:400]}")
    pid = r.json()["prompt_id"]
    deadline = time.time() + timeout
    while time.time() < deadline:
        h = httpx.get(f"{COMFY_URL}/history/{pid}", timeout=15.0).json()
        if pid in h:
            st = h[pid].get("status", {})
            if st.get("status_str") == "error":
                raise RuntimeError(f"comfy error: {json.dumps(st.get('messages'))[:400]}")
            imgs = h[pid].get("outputs", {}).get(str(save), {}).get("images") or []
            if imgs:
                im = imgs[0]
                raw = httpx.get(f"{COMFY_URL}/view", timeout=60.0, params={
                    "filename": im["filename"], "subfolder": im.get("subfolder", ""),
                    "type": im.get("type", "output")}).content
                return Image.open(io.BytesIO(raw)).convert("RGB")
        time.sleep(0.25)   # tighter than 1 s — the paint itself is only seconds
    raise TimeoutError("comfy did not finish in time")


# ---------------------------------------------------------------------------
# the NanoGPT painter: z-image-turbo over its images API (no seed, steps, CFG or
# negative; prompt <= 1200 chars). It writes the same canvas the ComfyUI path
# does, so nothing downstream changes.
# ---------------------------------------------------------------------------

_NANO = {"at": 0.0, "subscribed": False, "left": None, "paints": 0, "fails": 0,
         "halt": False}
_NANO_LOCK = threading.RLock()  # NOT _lock: status() is polled while a paint runs
_NANO_SIZE = (1024, 1536)       # the listed size nearest the 1024x1408 canvas


def _nano_url(url):
    """The real URL, or the same path on SOVEREIGN_NANOGPT_UPSTREAM (the probe's fake)."""
    up = os.environ.get("SOVEREIGN_NANOGPT_UPSTREAM", "").rstrip("/")
    return up + url[len("https://nano-gpt.com"):] if up else url


def nanogpt_quota(force=False):
    """{'subscribed': bool, 'images_left': int|None, 'paid_ok': bool}. Read from the
    subscription usage endpoint, cached 60 s (a paint decrements it between reads;
    every 50th paint forces a re-read). images_left None = unknown, treated as none."""
    import llama_launch
    import llm_providers as LP
    with _NANO_LOCK:
        if force or time.time() - _NANO["at"] >= 60:
            sub, left, mode = False, None, None
            try:
                r = httpx.get(_nano_url(LP.NANOGPT_SUB_USAGE), timeout=15.0,
                              headers={"Authorization": "Bearer " + LP.read_key("nanogpt")})
                if r.status_code != 200:
                    print(f"[portraits] nanogpt usage HTTP {r.status_code}")
                else:
                    d = r.json()
                    sub = bool((d.get("active") or d.get("state") in ("active", "grace"))
                               and (d.get("limits") or {}).get("dailyImages"))
                    mode = (d.get("routing") or {}).get("recommendedMode")
                    di = d.get("dailyImages") or {}
                    if sub and not di.get("degraded") and isinstance(di.get("remaining"), (int, float)):
                        left = max(0, int(di["remaining"]))
            except Exception as e:
                print(f"[portraits] nanogpt usage unreadable: {type(e).__name__}")
            _NANO.update(at=time.time(), subscribed=sub, left=left, paints=0, mode=mode)
            if force:
                # Only a NEW run (drain / paint_cast force the read) clears a
                # halt. The 60 s cache expiring mid-run must not: it wiped the
                # flag a 90 s timeout had just set and the queue kept hammering
                # a failing endpoint.
                _NANO.update(fails=0, halt=False)
        paid = bool(llama_launch._read_machine_settings().get("nanogpt_paid_portraits", False))
        return {"subscribed": _NANO["subscribed"], "images_left": _NANO["left"], "paid_ok": paid,
                "recommended_mode": _NANO.get("mode")}


def _nano_may_paint():
    """One more image may be asked for: nothing halted the run (402/401/429, three
    failures in a row), and either the subscription has images left today or the
    player opted in to paying per image. Never spends silently."""
    q = nanogpt_quota()
    if _NANO["halt"]:
        return False
    return bool((q["subscribed"] and (q["images_left"] or 0) > 0) or q["paid_ok"])


def _render_nanogpt(spec, timeout=90):
    """The canvas image for this spec, or None (not painted; one log line with the
    HTTP status, never the key). Sends nothing when _nano_may_paint() says no."""
    import llm_providers as LP
    if not _nano_may_paint():
        return None
    W, H = portrait_mod.CANVAS_W, portrait_mod.CANVAS_H
    body = {"model": LP.NANOGPT_IMAGE_MODEL, "n": 1, "response_format": "b64_json",
            "prompt": spec.to_text_fitted(LP.NANOGPT_IMAGE_PROMPT_MAX)}
    status = 0
    try:
        for sep in ("x", "*"):          # the docs show 1024x1024, the model list 1024*1024
            body["size"] = f"{_NANO_SIZE[0]}{sep}{_NANO_SIZE[1]}"
            r = httpx.post(_nano_url(LP.NANOGPT_BASE) + "/images/generations", json=body,
                           timeout=timeout,
                           headers={"Authorization": "Bearer " + LP.read_key("nanogpt")})
            status = r.status_code
            if status != 400:           # a 400 on the size spelling costs nothing
                break
        if status != 200:
            raise RuntimeError(f"HTTP {status}")
        j = r.json()
        raw = base64.b64decode(j["data"][0]["b64_json"])
        # cover-fit then centre-crop: 1024x1536 -> the 1024x1408 canvas (64 rows off each end)
        img = ImageOps.fit(Image.open(io.BytesIO(raw)).convert("RGB"), (W, H),
                           method=Image.LANCZOS)
    except Exception as e:
        print(f"[portraits] nanogpt not painted: {type(e).__name__} {LP.scrub_secrets(str(e))} (HTTP {status})"[:200])
        with _NANO_LOCK:
            _NANO["fails"] += 1
            if status in (401, 402, 429) or _NANO["fails"] >= 3:
                _NANO["halt"] = True    # out of money / rate-limited / down: stop the run
        return None
    with _NANO_LOCK:
        _NANO["fails"] = 0
        _NANO["paints"] += 1
        if _NANO["left"] is not None:
            _NANO["left"] = max(0, _NANO["left"] - 1)
        if _NANO["paints"] >= 50:
            _NANO["at"] = 0.0           # re-read the usage on the next question
    print(f"[portraits] nanogpt painted (cost {j.get('cost')}, paid by {j.get('paymentSource')})")
    return img


def paint(conn, cid):
    """One soul -> two PNGs. Assumes ComfyUI is already up (the drain owns that)."""
    soul = portrait_mod.load_soul(conn, cid)
    if not soul:
        return None
    rec, age, titles = soul
    spec = portrait_mod.compose(rec, age, titles)
    # Seed: normally the dynasty face (a child inherits a parent's face-seed, so
    # the family look runs down the generations). But if the player has REROLLED
    # this face, a bumped variant seed wins — a fresh, unique face that leaves the
    # dynasty. Each reroll bumps again, so it always comes back someone new.
    # An IDENTICAL TWIN not rerolled itself wears its anchor's face — the
    # anchor's own reroll included (portrait._twin_anchor, wg-tweaks T4).
    n = _reroll_count(conn, cid)
    face = cid
    anchor = None
    if not n:
        anchor = portrait_mod._twin_anchor(conn, cid)
        if anchor:
            face, n = anchor, _reroll_count(conn, anchor)
    if painter_kind() == "nanogpt":
        # No seed to share, so an identical twin COPIES its anchor's painted
        # files (painting the anchor first when it has none): one request, two faces.
        if anchor:
            if not is_painted(anchor) and not paint(conn, anchor):
                return None
            os.makedirs(world_paths.portraits_dir(), exist_ok=True)
            shutil.copyfile(portrait_path(anchor), portrait_path(cid))
            shutil.copyfile(avatar_path(anchor), avatar_path(cid))
            return avatar_path(cid)
        img = _render_nanogpt(spec)
        if img is None:
            return None                 # not painted: it stays queued
    else:
        seed = (portrait_mod.portrait_seed(face, variant=n) if n
                else portrait_mod.dynasty_seed(conn, face))
        img = _render(spec, seed)
    os.makedirs(world_paths.portraits_dir(), exist_ok=True)
    img.save(portrait_path(cid))
    portrait_mod.crop_avatar(img).save(avatar_path(cid))
    return avatar_path(cid)


# ---------------------------------------------------------------------------
# the drain — the whole point of this module
# ---------------------------------------------------------------------------

def _pending_of(conn, cids):
    """pending(), narrowed to `cids` when given (the dossier's 'Only <name>')."""
    todo = pending(conn)
    if cids is not None:
        want = set(cids)
        todo = [c for c in todo if c in want]
    return todo


def drain(conn, swap_models=True, cids=None, _reserved=False):
    """Paint everything queued, in ONE batch, paying the model swap once.

    `cids` paints only those souls; everyone else stays queued for bedtime. That
    is the PLAYER's explicit choice from the dossier ('Only <name>',
    bugs/triaged/20261120-122437-can-i-have-an-option-to-only-paint-one-p) — the
    rule above (never a turn for a single portrait) binds the AUTOMATIC paths,
    which all still pass no `cids` and batch. `_reserved`: drain_async already
    set the painting state for us (its job releases it however drain exits).

    Order matters: quiesce so nothing calls the dialogue model we are about to
    kill, kill it, paint, then bring it back BEFORE clearing maintenance — so the
    player never wakes into a world that cannot speak.
    """
    import world_manager

    todo = _pending_of(conn, cids)
    if not todo or not can_paint(refresh=True):
        return 0                                # the free case: met nobody, do nothing
    import llama_launch
    kind = painter_kind()
    # The model swap exists to free VRAM for ComfyUI. NanoGPT paints on its servers
    # and a cloud dialogue bridge holds no VRAM, so neither stops the model or holds
    # maintenance - only local ComfyUI beside a LOCAL model swaps.
    swap_models = swap_models and kind == "comfy" and not llama_launch.api_mode()
    if kind == "nanogpt":
        nanogpt_quota(force=True)

    with _lock:
        if _state["painting"] and not _reserved:
            return 0                            # single-flight
        _state.update(painting=True, done=0, total=len(todo), error=None)

    painted = 0
    try:
        if swap_models:
            world_manager.maintenance.set()
            world_manager.wait_for_drain(target=1, timeout=8.0)
            if _stop_llama:
                _stop_llama()

        if kind == "comfy" and not start_comfy():
            raise RuntimeError("ComfyUI would not start")

        for cid in todo:
            if kind == "nanogpt" and not _nano_may_paint():
                break                           # quota spent / halted: the rest stay queued
            # C16 (bugs-1121b D2): a save mid-drain reopens the world and closes
            # the handle this job captured - re-read the live one per face.
            conn = world_manager.live_conn(conn)
            try:
                if paint(conn, cid):
                    painted += 1
            except Exception as e:
                print(f"[portraits] {cid} failed: {e}")
            with _lock:
                _state["done"] += 1

        # Drop the queue to whatever still has no face (a failure stays queued
        # and gets another go next sleep).
        conn = world_manager.live_conn(conn)
        with world_manager.writing("portraits-queue") as _ok:
            if _ok:
                _save_queue(conn, [c for c in _load_queue(conn) if not is_painted(c)])
    except Exception as e:
        with _lock:
            _state["error"] = str(e)[:200]
        print(f"[portraits] drain failed: {e}")
    finally:
        if kind == "comfy":
            stop_comfy()
        try:
            if swap_models:
                if _start_llama:
                    _start_llama()              # blocks until the model answers
                world_manager.maintenance.clear()
        finally:
            if not _reserved:                   # drain_async's job releases its own (D2)
                with _lock:
                    _state["painting"] = False
    return painted


def kill_llama_anywhere():
    """Take the GPU by force.

    Used ONLY by the world-gen child, which needs the card but does not own the
    parent's llama_process handle. Killing it here is safe and even tidy: the
    next backend boot finds :8080 silent and relaunches the model — and that boot
    is happening anyway, because entering a freshly forged world restarts the
    server. The player reads the intro while it loads.
    """
    try:
        subprocess.run(["taskkill", "/IM", "llama-server.exe", "/F"],
                       capture_output=True, timeout=30)
    except Exception:
        pass


# What the player is told while the painter wakes. Measured on a 197 s genesis,
# the warm-up — ComfyUI booting, then Z-Image and its encoder climbing into
# VRAM on the first prompt — was 42 s in which NOTHING reported at all, and the
# bar sat frozen. These lines are the plain truth, dressed: the painter really
# is setting up before anybody sits.
_WARM_LINES = [
    "Waking the painter from his lodgings",
    "Grinding pigments — lapis, verdigris, bone black",
    "Stretching the vellum over the frame",
    "Mixing the ground, and laying it thin",
    "Setting the first sitter before the window",
]


def _warm_beat(progress, lo, hi, stop):
    """Creep the bar across the warm-up span while nothing else can report.

    Asymptotic, and never arriving: two thirds of the way at 20 s, within a
    hair of the top at 60 s, and it CANNOT overshoot into the painting span
    however long ComfyUI sulks. The first real face jumps past it.
    """
    import math
    t0 = time.time()
    i = 0
    while not stop.wait(2.0):
        dt = time.time() - t0
        pct = lo + (hi - lo) * (1.0 - math.exp(-dt / 22.0))
        # The bar moves every beat, the LINE only every other one, and it holds
        # on the last rather than wrapping — a prewarmed painter now wakes in
        # about twelve seconds, and a list that looped back round to "Waking
        # the painter" after ten of them read as a stall, not as progress.
        progress.report("portraits", pct,
                        _WARM_LINES[min(i // 2, len(_WARM_LINES) - 1)])
        i += 1


def paint_cast(conn, cids, progress=None, lo=98, warm_hi=None, hi=100):
    """World-gen: paint the intro cast in one batch, with the GPU to ourselves.

    Enrichment has finished, so nothing else wants the dialogue model. This is
    the cheapest model swap in the game — the player is not even in the world yet.

    The span comes in two halves: lo..warm_hi is the painter waking (process
    boot and the first VRAM load, reported by a heartbeat because nothing else
    can), and warm_hi..hi is one step per face.
    """
    todo = [c for c in dict.fromkeys(cids) if c and not is_painted(c)]
    # Off on this machine (Vulkan, or the Settings toggle): never kill llama
    # for a painter that will not run.
    if not todo or not can_paint(refresh=True):
        release_prewarm()
        return 0
    if warm_hi is None:
        warm_hi = lo
    import llama_launch
    kind = painter_kind()
    if kind == "nanogpt":
        nanogpt_quota(force=True)
    elif not llama_launch.api_mode():
        kill_llama_anywhere()       # local ComfyUI needs the card; a cloud bridge holds none

    beat = None
    stop = threading.Event()
    if progress is not None and warm_hi > lo and kind == "comfy":
        beat = threading.Thread(target=_warm_beat,
                                args=(progress, lo, warm_hi, stop),
                                name="portrait-warm-beat", daemon=True)
        beat.start()
    try:
        if kind == "comfy" and not start_comfy():
            raise RuntimeError("ComfyUI would not start")

        painted = 0
        try:
            for i, cid in enumerate(todo):
                if kind == "nanogpt" and not _nano_may_paint():
                    break                       # quota spent: the rest wait for tomorrow
                try:
                    if paint(conn, cid):
                        painted += 1
                except Exception as e:
                    print(f"[portraits] {cid} failed: {e}")
                # The first face ends the warm-up: the models are up, and from
                # here the bar can be told the plain truth, one sitter at a time.
                if beat is not None:
                    stop.set()
                    beat.join(timeout=3.0)
                    beat = None
                if progress:
                    progress.report(
                        "portraits",
                        warm_hi + (hi - warm_hi) * (i + 1) / len(todo),
                        f"Sitting the household for their portraits ({i + 1}/{len(todo)})")
        finally:
            if kind == "comfy":
                stop_comfy()
        return painted
    finally:
        stop.set()
        if beat is not None:
            beat.join(timeout=3.0)


def drain_async(conn, cids=None, restore_cid=None):
    """Kick a drain onto the background slot. Returns False if one is already in
    flight or there is nothing to do (judged on the FILTERED list, so a target
    already painted never kills llama for 0 faces).

    The painting state is RESERVED here, synchronously under _lock (neon #8,
    bugs-1121b D): it used to be set only once the thread reached drain(), and a
    reroll in that gap archived the face to _prev and then failed to start,
    blanking the portrait. Released by the job's finally however drain() exits,
    or here if the slot refuses. (A job skipped because the realm is closing
    never runs at all; that is a quit, so the flag dies with the process.)
    `restore_cid`: a rerolled soul whose archived face comes back if the drain
    ends without painting them (ComfyUI would not start) - never a blank plate."""
    if not _pending_of(conn, cids):
        return False
    with _lock:
        if _state["painting"]:
            return False
        _state.update(painting=True, done=0, total=0, error=None)
    import tick_engine
    # A painter, not the dialogue model: not held by the multi-person parley gate.
    def _job(_evs):
        try:
            drain(conn, cids=cids, _reserved=True)
        finally:
            with _lock:                         # restore BEFORE release: no reroll between
                if restore_cid and not is_painted(restore_cid):
                    try:
                        import world_manager
                        keep_portrait(world_manager.live_conn(conn), restore_cid, "old")
                    except Exception as e:
                        print(f"[portraits] restore {restore_cid} failed: {e}")
                _state["painting"] = False      # drain's own finally, or its early return
    try:
        ok = tick_engine.queue_background(_job, llm=False)
    except Exception:
        ok = False
    if not ok:
        with _lock:
            _state["painting"] = False
    return ok


def reroll_and_drain_async(conn, cid, only_one=False):
    """The dossier's reroll, ATOMIC (neon #8 / carbon #4, bugs-1121b D2): the busy
    check, reroll() (archive to _prev + seed bump) and the queueing all happen under
    _lock, so a bedtime drain or a second reroll cannot start in between; and if the
    drain cannot be queued the archived face is restored (keep_portrait 'old' moves
    the PNGs back and steps the seed back down) - a reroll never leaves a blank
    plate. Returns 'started', 'busy' (nothing touched), 'none' (no face of theirs
    to paint) or 'refused' (face restored; a first paint stays queued for bedtime)."""
    with _lock:                                 # RLock: drain_async re-enters it
        if _state["painting"]:
            return "busy"
        archived = is_painted(cid)
        if not reroll(conn, cid):
            return "none"
        if drain_async(conn, cids=[cid] if only_one else None,
                       restore_cid=cid if archived else None):
            return "started"
        if archived:
            keep_portrait(conn, cid, "old")
        return "refused"


def busy():
    """The painters are at work, or reserved to start (refuse a reroll first)."""
    with _lock:
        return bool(_state["painting"])
