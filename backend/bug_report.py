"""The bug inbox — the player files a bug in one keypress, without leaving play.

Two calls, in this order, from game/src/ui/BugReport.ts:

  POST /api/bugs/snap    the instant the hotkey is pressed, BEFORE the report box
                         opens: grab the real screen (Pillow ImageGrab — the game
                         runs in a browser --app window, which cannot screenshot
                         its own DOM without a permission prompt, and a canvas
                         grab would miss every panel), and remember where
                         logs/backend.log stood at that moment.
  POST /api/bugs/submit  when the player clicks File it: write one folder under
                         bugs/inbox/ holding the description, the screenshot, the
                         client's state + console + recent calls, the backend log
                         up to the keypress, and the newest dialogue prompts.

It is an INBOX, not a live channel: reports pile up while the player plays and
are triaged later in one pass (.claude/skills/bug-inbox/SKILL.md). Nothing here
touches the world or the database — a report must be fileable when the world is
the thing that broke.
"""
from __future__ import annotations

import base64
import collections
import io
import json
import math
import os
import re
import threading
import time
import urllib.request
import uuid
import zipfile
from datetime import datetime
from pathlib import Path
from typing import Any

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel

router = APIRouter()

def _main_checkout(root: Path) -> Path:
    """A worktree's `.git` is a FILE naming <main>/.git/worktrees/<name>: the
    inbox and the logs live in the main checkout (the triage skill looks
    there, and wt_clean would delete a worktree's copy with the worktree)."""
    g = root / ".git"
    try:
        if g.is_file():
            line = g.read_text(encoding="utf-8").strip()
            if line.startswith("gitdir:"):
                gitdir = Path(line[len("gitdir:"):].strip())
                if gitdir.parent.name == "worktrees":
                    return gitdir.parent.parent.parent
    except OSError:
        pass
    return root


_ROOT = _main_checkout(Path(__file__).resolve().parent.parent)
_LOGS = _ROOT / "logs"
_INBOX = _ROOT / "bugs" / "inbox"
_PROMPT_RING = _ROOT / "backend" / "prompt_ring"

# How much log to keep. The backend log runs ~1 MB an hour of play with the
# DEBUG dumps; the last 768 KB before the keypress covers the few minutes a
# bug report is ever about.
_LOG_BYTES_BEFORE = 768 * 1024
_LOG_BYTES_AFTER = 256 * 1024
_ERR_LOG_BYTES = 128 * 1024
_CLIENT_LOG_BYTES = 32 * 1024
_GEN_LOG_BYTES = 256 * 1024
# llama-server's own log (main.py writes it beside itself): per-task prompt
# read and generation timings, slot launches and releases - the only record of
# what the MODEL did, which a slow-card report turns on (user, 2026-10-31).
_LLAMA_LOG = Path(__file__).resolve().parent / "llama_server_log.txt"
_LLAMA_LOG_BYTES = 256 * 1024
_PROMPTS_KEPT = 2

# A snap the player abandoned (Esc) is dropped after this long; at most a few
# are held at once — each is a full-resolution screen in memory.
_SNAP_TTL_S = 30 * 60
_SNAP_MAX = 4

_snaps: dict[str, dict[str, Any]] = {}
_snaps_lock = threading.Lock()
_mem_prompts: collections.deque[str] = collections.deque(maxlen=_PROMPTS_KEPT)
_mem_prompts_lock = threading.Lock()


def record_prompt(text: str) -> None:
    """Keep the newest prompts in memory so dist builds leave no raw prompt files on disk."""
    with _mem_prompts_lock:
        _mem_prompts.append(str(text))


class SnapRequest(BaseModel):
    # The browser window's rect in CSS px and the device pixel ratio, so the
    # grab can be cut down to the game on a multi-monitor desk.
    screen_x: float = 0
    screen_y: float = 0
    outer_w: float = 0
    outer_h: float = 0
    dpr: float = 1


class Mark(BaseModel):
    # What the player drew on the shot, in 0..1 image coordinates so it is
    # independent of how big the box showed it: a freehand `pen` stroke, or a
    # `box` from its first point to its last.
    tool: str = "pen"
    color: str = "#ff3b30"
    points: list[list[float]] = []


class SubmitRequest(BaseModel):
    snap_id: str = ""
    description: str = ""
    severity: str = ""
    include_prompts: bool = True
    include_screenshot: bool = True
    client: dict[str, Any] = {}
    marks: list[Mark] = []


_HEX = re.compile(r"^#[0-9a-fA-F]{6}$")
# Far beyond any honest report (the client keeps ~1 point per pixel of the
# shot); a cap so a runaway payload cannot stall the threadpool in Pillow.
_MARKS_MAX = 200
_POINTS_MAX = 5000


def _clean_points(m: Mark) -> list[tuple[float, float]]:
    """A mark's points as finite 0..1 pairs; anything else is dropped."""
    out = []
    for p in m.points[:_POINTS_MAX]:
        if len(p) >= 2 and math.isfinite(p[0]) and math.isfinite(p[1]):
            out.append((min(max(p[0], 0.0), 1.0), min(max(p[1], 0.0), 1.0)))
    return out


def _draw_marks(img, marks: list[Mark]):
    """The shot with the player's marks burned in at full resolution — drawn
    here rather than uploaded from the page, so a 5K screen keeps 5K lines."""
    from PIL import ImageDraw

    out = img.convert("RGB")
    d = ImageDraw.Draw(out)
    w, h = out.size
    width = max(3, round(max(w, h) / 450))
    for m in marks:
        pts = [(x * w, y * h) for x, y in _clean_points(m)]
        if not pts:
            continue
        color = m.color if _HEX.match(m.color or "") else "#ff3b30"
        if m.tool == "box":
            (x0, y0), (x1, y1) = pts[0], pts[-1]
            d.rectangle((min(x0, x1), min(y0, y1), max(x0, x1), max(y0, y1)), outline=color, width=width)
        elif len(pts) == 1:
            x, y = pts[0]
            d.ellipse((x - width, y - width, x + width, y + width), fill=color)
        else:
            d.line(pts, fill=color, width=width, joint="curve")
            r = width / 2
            for x, y in (pts[0], pts[-1]):  # round caps; PIL's ends are square
                d.ellipse((x - r, y - r, x + r, y + r), fill=color)
    return out


def _virtual_origin() -> tuple[int, int]:
    """Top-left of the Windows virtual desktop: ImageGrab(all_screens=True)
    puts it at (0, 0), and a monitor left of the primary makes it negative."""
    try:
        import ctypes

        u = ctypes.windll.user32
        return int(u.GetSystemMetrics(76)), int(u.GetSystemMetrics(77))
    except Exception:
        return 0, 0


def _grab_win32_window():
    """Capture the foreground Project Sovereign window via Win32 PrintWindow (PW_RENDERFULLCONTENT=2)."""
    if os.name != "nt":
        return None
    try:
        import ctypes, struct
        from ctypes import wintypes
        from PIL import Image
        u32, g32, p_t = ctypes.WinDLL("user32"), ctypes.WinDLL("gdi32"), ctypes.c_void_p
        for lib, fn, args, res in (
            (u32, "GetForegroundWindow", [], p_t), (u32, "GetWindowDC", [p_t], p_t),
            (u32, "GetWindowTextW", [p_t, ctypes.c_wchar_p, ctypes.c_int], ctypes.c_int),
            (u32, "GetWindowRect", [p_t, ctypes.POINTER(wintypes.RECT)], wintypes.BOOL),
            (u32, "PrintWindow", [p_t, p_t, wintypes.UINT], wintypes.BOOL), (u32, "ReleaseDC", [p_t, p_t], ctypes.c_int),
            (g32, "CreateCompatibleDC", [p_t], p_t), (g32, "SelectObject", [p_t, p_t], p_t),
            (g32, "CreateDIBSection", [p_t, p_t, wintypes.UINT, ctypes.POINTER(p_t), p_t, wintypes.DWORD], p_t),
            (g32, "DeleteObject", [p_t], wintypes.BOOL), (g32, "DeleteDC", [p_t], wintypes.BOOL),
        ):
            f = getattr(lib, fn); f.argtypes, f.restype = args, res
        hwnd, title, rect = u32.GetForegroundWindow(), ctypes.create_unicode_buffer(256), wintypes.RECT()
        if not (hwnd and u32.GetWindowTextW(hwnd, title, 256) and "sovereign" in title.value.lower()
                and u32.GetWindowRect(hwnd, ctypes.byref(rect))):
            return None
        w, h = rect.right - rect.left, rect.bottom - rect.top
        if w < 200 or h < 150:
            return None
        bmi = ctypes.create_string_buffer(struct.pack("<IiiHHIIiiII", 40, w, -h, 1, 32, 0, 0, 0, 0, 0, 0))
        wnd_dc = u32.GetWindowDC(hwnd)
        mem_dc = g32.CreateCompatibleDC(wnd_dc) if wnd_dc else None
        bits = p_t()
        hbmp = g32.CreateDIBSection(mem_dc, ctypes.byref(bmi), 0, ctypes.byref(bits), None, 0) if mem_dc else None
        old = g32.SelectObject(mem_dc, hbmp) if hbmp else None
        try:
            if hbmp and bits.value and u32.PrintWindow(hwnd, mem_dc, 2):
                img = Image.frombuffer("RGB", (w, h), ctypes.string_at(bits.value, w * h * 4), "raw", "BGRX", 0, 1).copy()
                return img if img.getbbox() is not None else None
            return None
        finally:
            if old: g32.SelectObject(mem_dc, old)
            if hbmp: g32.DeleteObject(hbmp)
            if mem_dc: g32.DeleteDC(mem_dc)
            if wnd_dc: u32.ReleaseDC(hwnd, wnd_dc)
    except Exception:
        return None


def _grab(req: SnapRequest):
    """Window-only screen grab: never falls back to an uncropped desktop."""
    if req.outer_w < 200 or req.outer_h < 150:
        return None
    if (win_img := _grab_win32_window()) is not None:
        return win_img
    from PIL import ImageGrab
    img = ImageGrab.grab(all_screens=True)
    ox, oy = _virtual_origin()
    d = req.dpr if req.dpr > 0 else 1.0
    l = max(0, round(req.screen_x * d) - ox)
    t = max(0, round(req.screen_y * d) - oy)
    r = min(img.width, round((req.screen_x + req.outer_w) * d) - ox)
    b = min(img.height, round((req.screen_y + req.outer_h) * d) - oy)
    return img.crop((l, t, r, b)) if (r - l >= 200 and b - t >= 150) else None


def _log_size(name: str) -> int:
    try:
        return (_LOGS / name).stat().st_size
    except OSError:
        return 0


def _tail(path: Path, end: int | None, nbytes: int) -> str:
    """The `nbytes` before byte `end` (None = the end of the file), cut to
    whole lines. Start Game.bat's redirect is held open by the backend itself,
    so this reads a file that is still being written — fine for a tail."""
    try:
        with path.open("rb") as f:
            f.seek(0, 2)
            size = f.tell()
            stop = size if end is None else min(end, size)
            start = max(0, stop - nbytes)
            f.seek(start)
            data = f.read(stop - start)
    except OSError as e:
        return _scrub(f"(could not read {path.name}: {e})\n")
    text = data.decode("utf-8", errors="replace")
    if start > 0 and "\n" in text:
        text = text.split("\n", 1)[1]
    return _scrub(text)


def _since(path: Path, start: int, nbytes: int) -> str:
    """What was written from byte `start` on (at most `nbytes`)."""
    try:
        with path.open("rb") as f:
            f.seek(start)
            data = f.read(nbytes)
    except OSError as e:
        return _scrub(f"(could not read {path.name}: {e})\n")
    return _scrub(data.decode("utf-8", errors="replace"))


_USER_PATH_RE = re.compile(r'(?i)[A-Z]:(?:\\\\|[\\/])Users(?:\\\\|[\\/])[^\\/\s"\'<>]+')
_STAMP_PFX = r"(?:\d{2}:\d{2}:\d{2}\.\d{3}\s+)?"
_TASTES_LINE_RE = re.compile(rf"(?m)^{_STAMP_PFX}\[gen\] the lord's tastes:.*\r?\n?")
_DLG_RESP_RE = re.compile(
    rf"(?:^{_STAMP_PFX})?--- DEBUG: Dialogue Generator Combined Response[^\n]*---.*?(?:^{_STAMP_PFX}-{{10,}}[ \t\r]*$|\Z)",
    re.S | re.M,
)
_DROPBOX_URL_RE = re.compile(r"^(?:https://\S+|http://127\.0\.0\.1(?::\d+)?(?:/\S*)?)$")
_UPLOAD_MAX_BYTES, _UPLOAD_MAX_WIDTH = 7_800_000, 1920


def _scrub(text: str) -> str:
    """Scrub API keys and local user/install paths. Fails CLOSED on error."""
    if not isinstance(text, str):
        return "[text withheld: scrub error]"
    try:
        import llm_providers
        s = llm_providers.scrub_secrets(text)
        for base, tag in ((str(_ROOT), "<GAME_DIR>"), (os.path.expanduser("~"), "<HOME>")):
            if base and len(base) >= 4:
                for v in {base, base.replace("\\", "/"), base.replace("\\", "\\\\")}:
                    s = re.sub(re.escape(v), tag, s, flags=re.I)
        return _USER_PATH_RE.sub("<USER_DIR>", s)
    except Exception:
        return "[text withheld: scrub error]"


def _strip_chat_bodies(client: dict[str, Any]) -> dict[str, Any]:
    calls = client.get("calls")
    return client if not isinstance(calls, list) else {**client, "calls": [
        {**c, "body": "[omitted]"} if isinstance(c, dict) and "/api/chat" in str(c.get("url") or "").lower() and "body" in c else c
        for c in calls
    ]}


def _read_version() -> str:
    try:
        p = _ROOT / "VERSION.txt"
        return " | ".join(ln.strip() for ln in p.read_text(encoding="utf-8", errors="replace").splitlines() if ln.strip())[:300] if p.is_file() else ""
    except OSError: return ""

def _install_id() -> str:
    wd = os.environ.get("SOVEREIGN_WORLDS_DIR")
    p = (Path(wd) if wd else (_ROOT / "backend" / "worlds")) / "install_id.txt"
    try:
        if p.is_file() and (existing := p.read_text(encoding="utf-8").strip()): return existing[:64]
        iid = str(uuid.uuid4())
        p.parent.mkdir(parents=True, exist_ok=True); p.write_text(iid + "\n", encoding="utf-8")
        return iid
    except OSError: return str(uuid.uuid4())

def _llm_summary() -> str:
    try:
        import llama_launch
        prov = llama_launch.llm_provider()
        if prov in ("claude", "nanogpt"): return f"{prov} / {llama_launch.cloud_model(prov)}"
        rt = llama_launch.read_runtime() or {}
        model = rt.get("model") or llama_launch._read_machine_settings().get("dialogue_model") or llama_launch.DEFAULT_MODEL
        if model == "custom":
            cg = getattr(llama_launch, "read_custom_gguf", lambda: "")()
            model = f"custom:{os.path.basename(cg)}" if cg else "custom"
        return f"{prov} / {model} (gpu={llama_launch.read_gpu_backend()})"
    except Exception: return ""

def _dropbox_url() -> str:
    url = (os.environ.get("SOVEREIGN_BUG_UPLOAD_URL") or "").strip()
    if not url:
        try:
            cfg = _ROOT / "bug_dropbox.json"
            d = json.loads(cfg.read_text(encoding="utf-8")) if cfg.is_file() else {}
            url = str(d.get("url") or "").strip() if isinstance(d, dict) else ""
        except (OSError, ValueError): return ""
    return url.rstrip("/") if _DROPBOX_URL_RE.match(url) else ""

def _build_upload_zip(folder: Path, img, drawn: list[Mark]) -> bytes:
    from PIL import Image
    def _jpg(im):
        im = im.convert("RGB")
        if im.width > _UPLOAD_MAX_WIDTH:
            im = im.resize((_UPLOAD_MAX_WIDTH, max(1, round(im.height * _UPLOAD_MAX_WIDTH / im.width))), Image.LANCZOS)
        b = io.BytesIO(); im.save(b, "JPEG", quality=82, optimize=True); return b.getvalue()
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        for p in sorted(folder.iterdir()):
            if p.is_file() and p.suffix.lower() in (".md", ".json", ".txt"): zf.write(p, arcname=p.name)
        if img is not None:
            if drawn: zf.writestr("screen_marked.jpg", _jpg(_draw_marks(img, drawn)))
            zf.writestr("screen.jpg", _jpg(img))
    return buf.getvalue()

def _upload_report(folder: Path, img, drawn: list[Mark], build_ver: str) -> bool:
    url = _dropbox_url()
    if not url: return False
    try:
        payload = _build_upload_zip(folder, img, drawn)
        if len(payload) > _UPLOAD_MAX_BYTES: payload = _build_upload_zip(folder, None, [])
        hdr_build = re.sub(r"[\r\n]+", " ", build_ver or "dev").strip()[:120] or "dev"
        req = urllib.request.Request(f"{url}/submit", data=payload, method="POST",
            headers={"Content-Type": "application/zip", "X-Sovereign-Build": hdr_build, "User-Agent": "ProjectSovereign-BugReport/1"})
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({})) if url.startswith("http://127.0.0.1") else urllib.request.build_opener()
        with opener.open(req, timeout=15) as resp: ok = 200 <= getattr(resp, "status", 0) < 300
        print(f"[bugs] upload -> {'ok' if ok else 'rejected'} ({len(payload)} B)", flush=True)
        return ok
    except Exception as e:
        print(f"[bugs] upload failed: {_scrub(repr(e))}", flush=True)
        return False

def _newest_prompts() -> list[str]:
    if os.environ.get("SOVEREIGN_DISTRIBUTABLE") == "1":
        with _mem_prompts_lock: return list(reversed(_mem_prompts))
    try:
        ring = sorted(_PROMPT_RING.glob("prompt_*.txt"), key=lambda p: p.stat().st_mtime, reverse=True)
        if ring: return [p.read_text(encoding="utf-8", errors="replace") for p in ring[:_PROMPTS_KEPT]]
    except OSError: pass
    with _mem_prompts_lock: return list(reversed(_mem_prompts))


def _prune_snaps() -> None:
    now = time.time()
    for k in [k for k, v in _snaps.items() if now - v["at"] > _SNAP_TTL_S]:
        _snaps.pop(k, None)
    while len(_snaps) > _SNAP_MAX:
        oldest = min(_snaps, key=lambda k: _snaps[k]["at"])
        _snaps.pop(oldest, None)


@router.post("/api/bugs/snap")
def bugs_snap(req: SnapRequest) -> dict[str, Any]:
    # A plain `def`: FastAPI runs it on the threadpool, so the grab never
    # stalls the event loop the pulse and the chat stream share.
    at = time.time()
    marks = {n: _log_size(n) for n in ("backend.log", "backend.err.log", "client.log")}
    prompts = _newest_prompts()
    try:
        img = _grab(req)
    except Exception as e:  # no display, Pillow missing — the report still files
        print(f"[bugs] snap: screen grab failed: {e!r}", flush=True)
        img = None
    snap_id = uuid.uuid4().hex[:12]
    thumb = ""
    if img is not None:
        t = img.convert("RGB")
        # 1280: the player draws on this, enlarged to most of the screen, so
        # it must stay sharp enough to aim at a single figure or a chip.
        t.thumbnail((1280, 1280))
        buf = io.BytesIO()
        t.save(buf, "JPEG", quality=82)
        thumb = "data:image/jpeg;base64," + base64.b64encode(buf.getvalue()).decode("ascii")
    with _snaps_lock:
        _snaps[snap_id] = {"at": at, "img": img, "marks": marks, "prompts": prompts}
        _prune_snaps()
    print(f"[bugs] snap {snap_id} {'%dx%d' % img.size if img else 'NO IMAGE'}", flush=True)
    return {"snap_id": snap_id, "thumb": thumb, "inbox_count": _inbox_count()}


def _slug(text: str) -> str:
    s = re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-")
    return s[:40].rstrip("-") or "bug"


def _inbox_count() -> int:
    try:
        return sum(1 for p in _INBOX.iterdir() if p.is_dir())
    except OSError:
        return 0


def _fmt_state(c: dict[str, Any]) -> list[str]:
    st = c.get("state") or {}
    rows = []
    for key, label in (
        ("tier", "Tier"),
        ("place", "Place"),
        ("clock", "Game time"),
        ("world", "World"),
        ("player", "Player"),
        ("menu", "Menu"),
        ("parley", "Parley"),
        ("follow", "Following"),
        ("engine", "Renderer"),
        ("viewport", "Viewport"),
    ):
        v = st.get(key)
        if v not in (None, "", [], {}):
            rows.append(f"- **{label}:** {v if isinstance(v, str) else json.dumps(v)}")
    return rows


@router.post("/api/bugs/submit")
def bugs_submit(req: SubmitRequest) -> dict[str, Any]:
    with _snaps_lock:
        snap = _snaps.pop(req.snap_id, None)
    at = snap["at"] if snap else time.time()
    when = datetime.fromtimestamp(at)
    desc = (req.description or "").strip()
    base = f"{when:%Y%m%d-%H%M%S}-{_slug(desc.splitlines()[0] if desc else '')}"
    folder = _INBOX / base
    k = 2
    while folder.exists():
        folder = _INBOX / f"{base}-{k}"
        k += 1
    try:
        folder.mkdir(parents=True)
    except OSError as e:
        raise HTTPException(500, f"could not create {folder}: {e}")

    files: list[str] = []
    failures: list[str] = []

    def attach(name: str, write) -> None:
        try:
            write(folder / name)
            files.append(name)
        except Exception as e:  # noted in report.md; the report still files
            failures.append(f"{name}: {e!r}")
            print(f"[bugs] {folder.name}: could not write {name}: {e!r}", flush=True)

    client_data = req.client if req.include_prompts else _strip_chat_bodies(req.client)
    attach("client.json", lambda f: f.write_text(
        _scrub(json.dumps(client_data, indent=1, ensure_ascii=False)), encoding="utf-8"))

    img = (snap["img"] if snap else None) if req.include_screenshot else None
    drawn: list[Mark] = []
    if img is not None:
        # compress_level 1: a 5K screen encodes in well under a second, and a
        # bug report is written once and read once.
        attach("screen.png", lambda f: img.save(f, "PNG", compress_level=1))
        drawn = [m for m in req.marks[:_MARKS_MAX] if _clean_points(m)]
        if drawn:
            attach("screen_marked.png", lambda f: _draw_marks(img, drawn).save(f, "PNG", compress_level=1))

    marks = snap["marks"] if snap else {}
    log_end = marks.get("backend.log")
    blog = (
        _tail(_LOGS / "backend.log", log_end, _LOG_BYTES_BEFORE)
        + "\n===== [bugs] HOTKEY PRESSED HERE — lines below were written while the report was typed =====\n"
        + (_since(_LOGS / "backend.log", log_end, _LOG_BYTES_AFTER) if log_end is not None else "")
    )
    if not req.include_prompts:
        blog = _DLG_RESP_RE.sub("[dialogue response omitted]", blog)
    attach("backend.log.txt", lambda f, t=_scrub(blog): f.write_text(t, encoding="utf-8"))
    for log, name, nbytes in (("backend.err.log", "backend.err.log.txt", _ERR_LOG_BYTES),
                              ("client.log", "client.log.txt", _CLIENT_LOG_BYTES)):
        text = _tail(_LOGS / log, marks.get(log), nbytes)
        if text.strip():
            attach(name, lambda f, t=text: f.write_text(t, encoding="utf-8"))
    if _LLAMA_LOG.is_file():
        text = _tail(_LLAMA_LOG, None, _LLAMA_LOG_BYTES)
        if text.strip():
            attach("llama_server_log.txt", lambda f, t=text: f.write_text(t, encoding="utf-8"))

    # The active world's gen.log: world-gen runs in a child process whose output
    # never reaches backend.log, so a fault born at gen time (a gen-time doctor
    # skipped, a chronicle that fell back to the template) is only visible here.
    try:
        from db import world_paths as _wp
        gd = _wp.gen_dir()
        gen_log = Path(gd) / "gen.log" if gd else None
        if gen_log is not None and gen_log.is_file():
            text = _tail(gen_log, None, _GEN_LOG_BYTES)
            if not req.include_prompts:
                text = _TASTES_LINE_RE.sub("", text)
            if text.strip():
                attach("gen.log.txt", lambda f, t=_scrub(text): f.write_text(t, encoding="utf-8"))
    except Exception as e:
        failures.append(f"gen.log.txt: {e!r}")
    # A world BEING FORGED is not the active world yet: a report filed from the
    # progress bar carried the OLD world's gen.log and nothing of the new one
    # (2026-10-19). Every forge this server started that is not the active
    # world gets its own tail - running, or just failed on the red screen.
    try:
        from db import world_paths as _wp
        import worlds_api as _wa
        with _wa._gen_lock:
            forging = list(_wa._gen_children)
        forging = [w for w in forging if w != _wp.active_world_id()]
        for wid in forging:
            fl = Path(_wp.gen_dir(wid)) / "gen.log"
            if fl.is_file():
                text = _tail(fl, None, _GEN_LOG_BYTES)
                if not req.include_prompts:
                    text = _TASTES_LINE_RE.sub("", text)
                if text.strip():
                    attach(f"gen.forging.{wid}.log.txt",
                           lambda f, t=_scrub(text): f.write_text(t, encoding="utf-8"))
    except Exception as e:
        failures.append(f"gen.forging.log.txt: {e!r}")

    if req.include_prompts:
        for i, body in enumerate(snap["prompts"] if snap else _newest_prompts()):
            txt = body.decode("utf-8", errors="replace") if isinstance(body, (bytes, bytearray)) else str(body)
            attach(f"prompt_newest{i + 1}.txt", lambda f, t=_scrub(txt): f.write_text(t, encoding="utf-8"))

    console = client_data.get("console") or []
    errors = [e for e in console if isinstance(e, dict) and e.get("level") in ("error", "uncaught", "rejection")]
    failed = [
        c for c in (client_data.get("calls") or [])
        if isinstance(c, dict) and (c.get("error") or (isinstance(c.get("status"), int) and c["status"] >= 400))
    ]

    build_ver = _read_version()
    llm_info = _llm_summary()
    md = [
        f"# {desc.splitlines()[0][:100] if desc else '(no description)'}",
        "",
        f"- **Filed:** {when:%Y-%m-%d %H:%M:%S} (the moment the hotkey was pressed)",
        f"- **Install ID:** {_install_id()}",
    ]
    if build_ver:
        md.append(f"- **Build:** {build_ver}")
    if llm_info:
        md.append(f"- **LLM:** {llm_info}")
    if req.severity:
        md.append(f"- **Severity:** {req.severity}")
    md += _fmt_state(client_data)
    md.append(f"- **Client errors in the last {len(console)} console lines:** {len(errors)}")
    md.append(f"- **Failed API calls in the last {len(client_data.get('calls') or [])}:** {len(failed)}")
    if "screen_marked.png" in files:
        md.append(f"- **Screenshot:** the player marked it ({len(drawn)} mark"
                  f"{'' if len(drawn) == 1 else 's'}) — look at `screen_marked.png` first")
    if not req.include_screenshot:
        md.append("- **Screenshot:** omitted by player")
    elif not snap or img is None:
        md.append("- **Screenshot:** none — the snap was missing, unavailable, or had expired")
    if failures:
        md.append(f"- **Attachments that failed to write:** {'; '.join(failures)}")
    md += ["", "## What the player said", "", desc or "(nothing typed)", ""]
    if errors:
        md += ["## Client errors (newest last)", "", "```"]
        md += [f"[{e.get('t', '')}] {e.get('level')}: {str(e.get('msg', ''))[:600]}" for e in errors[-12:]]
        md += ["```", ""]
    if failed:
        md += ["## Failed calls (newest last)", "", "```"]
        md += [
            f"[{c.get('t', '')}] {c.get('method', '')} {c.get('url', '')} -> {c.get('status') or c.get('error')}"
            for c in failed[-12:]
        ]
        md += ["```", ""]
    md += ["## Files", ""] + [f"- `{f}`" for f in files] + [""]
    (folder / "report.md").write_text(_scrub("\n".join(md)), encoding="utf-8")

    uploaded = _upload_report(folder, img, drawn, build_ver)
    rel = (folder.relative_to(_ROOT) if folder.is_relative_to(_ROOT) else folder).as_posix()
    print(f"[bugs] filed {rel} ({len(desc)} chars, {len(files)} files, uploaded={uploaded})", flush=True)
    return {"ok": True, "path": rel, "inbox_count": _inbox_count(), "uploaded": uploaded}
