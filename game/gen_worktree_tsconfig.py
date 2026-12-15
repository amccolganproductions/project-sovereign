#!/usr/bin/env python3
"""Generate game/tsconfig.worktree.json for typechecking inside a git worktree.

WHY THIS EXISTS:
A git worktree under .claude/worktrees/<name>/ does not contain its own node_modules.
Junctioning or symlinking node_modules into a worktree is forbidden by project law
because `git worktree remove --force` traverses directory junctions and destroys
the real node_modules in the main checkout.

Instead, this script points TypeScript at the main checkout's `game/node_modules`
via compilerOptions `paths` and `typeRoots`.

FALLBACK (--types-node-only):
`game/tsconfig.json` includes "vite/client" in `types`. Because "vite/client" is a
slash-bearing entry, resolving it through `typeRoots` may fail across remapped paths.
Passing `--types-node-only` overrides `types` to `["node"]`, dropping Vite's ambient
globals while preserving full Babylon.js typechecking.
"""

import argparse
import json
import os
import subprocess
import sys


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Generate tsconfig.worktree.json pointing at the main checkout's node_modules."
    )
    parser.add_argument(
        "--types-node-only",
        action="store_true",
        help="Override compilerOptions.types to ['node'], dropping 'vite/client' ambient types if resolution fails.",
    )
    args = parser.parse_args()

    here = os.path.dirname(os.path.abspath(__file__))

    # 1. Locate the main checkout via git common dir
    try:
        raw = subprocess.run(
            ["git", "rev-parse", "--git-common-dir"],
            cwd=here,
            capture_output=True,
            text=True,
            check=True,
        ).stdout.strip()
    except subprocess.CalledProcessError as exc:
        sys.exit(f"Error: failed to determine git common dir: {exc}")

    # From a WORKTREE this is absolute. From the MAIN checkout it is RELATIVE, and
    # relative to `here` (where git ran), NOT to os.getcwd(). Calling abspath() on
    # it directly resolves against the wrong base and lands a directory too high.
    common = raw if os.path.isabs(raw) else os.path.join(here, raw)
    common = os.path.abspath(common)
    if os.path.basename(common) != ".git":
        sys.exit(f"Error: expected common dir ending in '.git', got: {common}")
    main_checkout = os.path.dirname(common)

    # Locate current worktree root
    try:
        worktree_root = subprocess.run(
            ["git", "rev-parse", "--show-toplevel"],
            cwd=here,
            capture_output=True,
            text=True,
            check=True,
        ).stdout.strip()
    except subprocess.CalledProcessError as exc:
        sys.exit(f"Error: failed to determine worktree top-level: {exc}")
    worktree_root = os.path.abspath(worktree_root)

    # 2. Refuse if running from the main checkout
    # Generating a self-pointing config in the main checkout would mask a genuine
    # missing `npm install` and mislead developers.
    if os.path.normcase(main_checkout) == os.path.normcase(worktree_root):
        sys.exit(
            f"Error: running inside main checkout ({main_checkout}), not a git worktree.\n"
            "Generating a worktree tsconfig here would mask a missing 'npm install'.\n"
            "Run 'npm ci' in game/ instead."
        )

    # 3. Verify MAIN/game/node_modules exists
    main_node_modules = os.path.join(main_checkout, "game", "node_modules")
    if not os.path.isdir(main_node_modules):
        sys.exit(
            f"Error: main checkout node_modules not found at '{main_node_modules}'.\n"
            f"Run 'npm ci' in the main checkout ({main_checkout}/game) first."
        )

    # 4. Write game/tsconfig.worktree.json next to game/tsconfig.json
    main_posix = main_checkout.replace("\\", "/")
    worktree_posix = worktree_root.replace("\\", "/")

    # EVERY LINE OF THIS BLOCK IS LOAD-BEARING, AND EACH ONE FIXES AN ERROR
    # THAT tsc ACTUALLY EMITTED HERE. Do not "tidy" it without re-running the
    # typecheck from a worktree.
    #
    #  * NO `baseUrl`. This repo is on typescript 6.0.3, where baseUrl is
    #    deprecated and errors out (TS5101) -- it stops working entirely in 7.
    #    It is also unnecessary: absolute `paths` targets need no base.
    #
    #  * TWO typeRoots. `types` in the real tsconfig is ["vite/client", "node"].
    #    "node" wants <root>/@types/node, but "vite/client" is a SLASH-BEARING
    #    entry resolved as <root>/vite/client -- so plain node_modules has to be
    #    a root as well, or tsc reports "Cannot find type definition file for
    #    'vite/client'" (TS2688).
    #
    #  * An EXACT mapping for `vite`, which outranks the wildcard. `paths`
    #    substitution lands on a real path and does NOT re-enter package
    #    "exports" resolution -- and vite's package.json declares no `types`
    #    and no `main`, only an exports map. So the wildcard finds the
    #    directory and no types in it ("Cannot find module 'vite'", TS2307 in
    #    vite.config.ts). Point at its declaration file directly.
    #    @babylonjs needs no such help: those packages have no exports map, so
    #    the wildcard resolves even their deep subpaths on its own.
    compiler_options: dict[str, object] = {
        "paths": {
            "vite": [f"{main_posix}/game/node_modules/vite/dist/node/index.d.ts"],
            "*": [f"{main_posix}/game/node_modules/*"],
        },
        "typeRoots": [
            f"{main_posix}/game/node_modules/@types",
            f"{main_posix}/game/node_modules",
        ],
    }
    if args.types_node_only:
        compiler_options["types"] = ["node"]

    worktree_tsconfig = {
        "_generated": (
            "Generated by game/gen_worktree_tsconfig.py — do not commit. "
            "Absolute paths point to main checkout node_modules."
        ),
        "extends": "./tsconfig.json",
        "compilerOptions": compiler_options,
    }

    out_file = os.path.join(here, "tsconfig.worktree.json")
    with open(out_file, "w", encoding="utf-8") as f:
        json.dump(worktree_tsconfig, f, indent=2)
        f.write("\n")

    # 5. Print exact tsc command to run afterwards
    tsc_bin = "tsc.cmd" if os.name == "nt" else "tsc"
    out_file_posix = f"{worktree_posix}/game/tsconfig.worktree.json"
    tsc_cmd = f"{main_posix}/game/node_modules/.bin/{tsc_bin} --project {out_file_posix}"

    print(f"Wrote {out_file}")
    print("Run typecheck with:")
    print(tsc_cmd)


if __name__ == "__main__":
    main()
