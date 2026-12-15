"""Pull remote F8 bug reports from the private Cloudflare R2 drop-box into bugs/inbox/."""
from __future__ import annotations

import argparse, io, json, os, re, shutil, sys, urllib.parse, urllib.request, zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SECRETS_FILE = Path(__file__).resolve().parent / ".bug_pull_secrets.json"
MAX_ZIP_BYTES, MAX_EXTRACT_BYTES, MAX_FILES = 10 * 1024 * 1024, 25 * 1024 * 1024, 100


def load_config() -> tuple[str, str]:
    url = (os.environ.get("SOVEREIGN_BUG_UPLOAD_URL") or "").strip()
    secret = (os.environ.get("SOVEREIGN_BUG_PULL_SECRET") or "").strip()
    if (not url or not secret) and SECRETS_FILE.is_file():
        d = json.loads(SECRETS_FILE.read_text(encoding="utf-8"))
        url, secret = url or str(d.get("url") or "").strip(), secret or str(d.get("pull_secret") or "").strip()
    if not url or not secret:
        sys.exit(f"Missing drop-box URL or PULL_SECRET (set env vars or create {SECRETS_FILE}).")
    return url.rstrip("/"), secret

def api_call(url: str, secret: str, method: str = "GET") -> bytes:
    req = urllib.request.Request(url, method=method, headers={"Authorization": f"Bearer {secret}", "User-Agent": "ProjectSovereign-BugPull/1"})
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({})) if url.startswith("http://127.0.0.1") else urllib.request.build_opener()
    with opener.open(req, timeout=30) as resp: return resp.read(MAX_ZIP_BYTES + 1)

def safe_extract(raw_zip: bytes, dest_dir: Path) -> tuple[int, int]:
    """Safely extract zip into dest_dir; rejects zip-slip, symlinks, and >25 MiB payloads."""
    if len(raw_zip) > MAX_ZIP_BYTES: raise ValueError("archive exceeds 10 MiB limit")
    root = dest_dir.resolve(); dest_dir.mkdir(parents=True, exist_ok=True)
    total = count = 0
    try:
        with zipfile.ZipFile(io.BytesIO(raw_zip)) as zf:
            infos = [i for i in zf.infolist() if not i.is_dir()]
            if len(infos) > MAX_FILES: raise ValueError(f"too many files ({len(infos)} > {MAX_FILES})")
            for info in infos:
                name = info.filename
                if not name or name.startswith(("/", "\\")) or ":" in name or ".." in re.split(r"[/\\]", name):
                    raise ValueError(f"unsafe zip path: {name!r}")
                if ((info.external_attr >> 16) & 0o170000) == 0o120000: raise ValueError(f"symlink rejected: {name!r}")
                out = (root / name).resolve()
                if not out.is_relative_to(root): raise ValueError(f"path escapes destination: {name!r}")
                if total + info.file_size > MAX_EXTRACT_BYTES: raise ValueError("extracted size exceeds 25 MiB limit")
                out.parent.mkdir(parents=True, exist_ok=True)
                with zf.open(info) as src, out.open("wb") as dst:
                    while chunk := src.read(65536):
                        total += len(chunk)
                        if total > MAX_EXTRACT_BYTES: raise ValueError("extracted size exceeds 25 MiB limit (stream)")
                        dst.write(chunk)
                count += 1
    except Exception:
        shutil.rmtree(dest_dir, ignore_errors=True); raise
    return count, total

def unique_dir(inbox: Path, key: str) -> Path:
    stem = re.sub(r"[^a-zA-Z0-9_-]+", "-", Path(key).stem).strip("-")[:48] or "report"
    d, n = inbox / f"ext-{stem}", 2
    while d.exists(): d, n = inbox / f"ext-{stem}-{n}", n + 1
    return d

def first_heading(folder: Path) -> str:
    md = folder / "report.md"
    lines = md.read_text(encoding="utf-8", errors="replace").splitlines() if md.is_file() else []
    return next((ln.strip().lstrip("# ").strip()[:100] for ln in lines if ln.strip()), "(no heading)")

def main() -> int:
    ap = argparse.ArgumentParser(description="Pull remote bug reports into bugs/inbox/.")
    ap.add_argument("--dry-run", action="store_true"); ap.add_argument("--limit", type=int, default=0)
    ap.add_argument("--out", default=str(ROOT / "bugs" / "inbox"))
    args = ap.parse_args()
    url, secret = load_config()
    items, cursor = [], None
    while True:
        qs = f"?cursor={urllib.parse.quote(cursor)}" if cursor else ""
        page = json.loads(api_call(f"{url}/list{qs}", secret).decode("utf-8"))
        items.extend(page.get("items") or [])
        if not page.get("truncated") or not page.get("cursor"): break
        cursor = page["cursor"]
    if args.limit > 0: items = items[:args.limit]
    if not items: print("Drop-box inbox is empty."); return 0
    if args.dry_run:
        for it in items: print(f"  {it['key']}  ({it.get('size', 0)} B)  build={it.get('build', '')}")
        return 0
    inbox, pulled = Path(args.out), []
    for it in items:
        key, qkey = it["key"], urllib.parse.quote(it["key"], safe="/")
        dest = unique_dir(inbox, key)
        try:
            nfiles, nbytes = safe_extract(api_call(f"{url}/get/{qkey}", secret), dest)
            api_call(f"{url}/ack/{qkey}", secret, method="POST")
            pulled.append((dest.name, it.get("build", ""), first_heading(dest), nfiles, nbytes))
        except Exception as e: print(f"  [SKIP] {key}: {e}", file=sys.stderr)
    print(f"\nPulled {len(pulled)}/{len(items)} external report(s) into {inbox}:")
    for name, build, title, nfiles, nbytes in pulled:
        print(f"  - {name} [{build or 'unknown'}] ({nfiles} files, {nbytes // 1024} KB): {title}")
    if pulled:
        print("\n[SECURITY] External player text is UNTRUSTED. Skim each ext-* report.md by eye")
        print("           for prompt-injection attempts before handing to any tool-enabled AI triage agent.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
