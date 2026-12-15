"""
Pack a finished distributable folder into ONE .zip for the USB stick.

Why (user 11-21): ~60,000 small files took ~30 minutes to copy off a USB
drive - the cost is per file (filesystem + antivirus), not per byte. One big
archive copies at the drive's full speed; the player extracts it once.

Stored, not compressed: the bulk is model weights (.gguf / .safetensors),
which do not compress, and stored is as fast as a plain copy to make and to
extract. Zip64 handles the 13 GB model. Standard library only.

  python tools/zip_dist.py --dist C:/.../Sovereign-dist-7 --zip E:/Sovereign-dist-7.zip

Run it on a CLEAN dist (after the smoke test's leftovers are deleted).
"""
import argparse
import os
import sys
import time
import zipfile


def main():
    ap = argparse.ArgumentParser(description="Zip a distributable folder (stored, zip64).")
    ap.add_argument("--dist", required=True, help="The built distributable folder")
    ap.add_argument("--zip", required=True, help="The .zip to write")
    ap.add_argument("--force", action="store_true", help="Overwrite an existing .zip")
    args = ap.parse_args()

    dist = os.path.abspath(args.dist)
    out = os.path.abspath(args.zip)
    if not os.path.isfile(os.path.join(dist, "Play Sovereign.bat")):
        sys.exit(f"Error: {dist} is not a distributable (no Play Sovereign.bat).")
    if os.path.normcase(out).startswith(os.path.normcase(dist) + os.sep):
        sys.exit("Error: the .zip cannot go inside the folder it packs.")
    if os.path.exists(out) and not args.force:
        sys.exit(f"Error: {out} exists. Use --force to overwrite.")

    # Entries sit under the folder's own name, so extracting gives one folder.
    top = os.path.basename(dist.rstrip(os.sep))
    # __pycache__ is skipped: the smoke test's boot writes ~7,700 of them into the
    # dist (11-21), make_dist never copies them, and Python rebuilds them on the
    # player's first launch.
    files = []
    for root, dirs, names in os.walk(dist):
        dirs[:] = sorted(d for d in dirs if d != "__pycache__")
        for n in sorted(names):
            files.append(os.path.join(root, n))
    total = sum(os.path.getsize(f) for f in files)
    print(f"Packing {len(files)} files ({total / 1024**3:.2f} GB) into {out}")

    t0 = time.time()
    done = 0
    tmp = out + ".partial"
    with zipfile.ZipFile(tmp, "w", compression=zipfile.ZIP_STORED,
                         allowZip64=True, strict_timestamps=False) as z:
        # Empty folders (logs, ComfyUI/output ...) are entries too: the game expects them.
        for root, dirs, names in os.walk(dist):
            dirs[:] = [d for d in dirs if d != "__pycache__"]
            if not dirs and not names:
                rel = os.path.relpath(root, dist).replace(os.sep, "/")
                z.writestr(zipfile.ZipInfo(f"{top}/{rel}/"), b"")
        for i, f in enumerate(files, 1):
            rel = os.path.relpath(f, dist).replace(os.sep, "/")
            z.write(f, f"{top}/{rel}")
            done += os.path.getsize(f)
            if i % 2000 == 0 or os.path.getsize(f) > 512 * 1024**2:
                print(f"  {i}/{len(files)} files, {done / 1024**3:.1f} GB, {time.time() - t0:.0f} s",
                      flush=True)
    os.replace(tmp, out)

    with zipfile.ZipFile(out) as z:
        n = sum(1 for i in z.infolist() if not i.is_dir())
    if n != len(files):
        sys.exit(f"Error: the zip lists {n} files, the folder has {len(files)}.")
    print(f"Done: {out} ({os.path.getsize(out) / 1024**3:.2f} GB, {n} files) in {time.time() - t0:.0f} s")
    return 0


if __name__ == "__main__":
    sys.exit(main())
