"""
Project Sovereign - Distributable Environment Fixup
Runs on the target PC using runtime/python313/python.exe to configure relocatable paths.
Standard library only; idempotent; prints what it changed.
"""
import os
import re
import sys


def _fixup_backend_pyvenv(cfg_path, py313_home, py313_exe, backend_venv_dir):
    with open(cfg_path, "r", encoding="utf-8") as f:
        lines = f.readlines()

    desired = {
        "home": py313_home,
        "executable": py313_exe,
        "command": f"{py313_exe} -m venv {backend_venv_dir}",
    }

    new_lines = []
    seen = set()
    changed = False

    for line in lines:
        stripped = line.strip()
        if "=" in stripped and not stripped.startswith("#"):
            k, v = stripped.split("=", 1)
            key = k.strip()
            val = v.strip()
            if key in desired:
                seen.add(key)
                target = desired[key]
                if val != target:
                    changed = True
                    new_lines.append(f"{key} = {target}\n")
                else:
                    new_lines.append(line)
                continue
        new_lines.append(line)

    for key, target in desired.items():
        if key not in seen:
            changed = True
            new_lines.append(f"{key} = {target}\n")

    if changed:
        with open(cfg_path, "w", encoding="utf-8") as f:
            f.writelines(new_lines)
        print(f"[dist_fixup] Updated {cfg_path}:")
        for k, v in desired.items():
            print(f"  {k} = {v}")
    else:
        print(f"[dist_fixup] {cfg_path} is already up to date.")


def _fixup_comfy_pyvenv(cfg_path, py312_home):
    with open(cfg_path, "r", encoding="utf-8") as f:
        lines = f.readlines()

    new_lines = []
    seen_home = False
    changed = False

    for line in lines:
        stripped = line.strip()
        if "=" in stripped and not stripped.startswith("#"):
            k, v = stripped.split("=", 1)
            key = k.strip()
            val = v.strip()
            if key == "home":
                seen_home = True
                if val != py312_home:
                    changed = True
                    new_lines.append(f"home = {py312_home}\n")
                else:
                    new_lines.append(line)
                continue
        new_lines.append(line)

    if not seen_home:
        changed = True
        new_lines.insert(0, f"home = {py312_home}\n")

    if changed:
        with open(cfg_path, "w", encoding="utf-8") as f:
            f.writelines(new_lines)
        print(f"[dist_fixup] Updated {cfg_path}: home = {py312_home}")
    else:
        print(f"[dist_fixup] {cfg_path} is already up to date.")


def _fixup_comfy_yaml(yaml_path, backend_forward):
    with open(yaml_path, "r", encoding="utf-8") as f:
        lines = f.readlines()

    new_lines = []
    in_sovereign = False
    changed = False

    for line in lines:
        stripped = line.strip()
        if stripped.startswith("sovereign:"):
            in_sovereign = True
            new_lines.append(line)
            continue
        elif in_sovereign and line and not line[0].isspace() and not stripped.startswith("#"):
            in_sovereign = False

        if in_sovereign and stripped.startswith("base_path:"):
            indent = line[:len(line) - len(line.lstrip())]
            target_line = f"{indent}base_path: {backend_forward}\n"
            if line != target_line:
                changed = True
                new_lines.append(target_line)
            else:
                new_lines.append(line)
            continue

        new_lines.append(line)

    if changed:
        with open(yaml_path, "w", encoding="utf-8") as f:
            f.writelines(new_lines)
        print(f"[dist_fixup] Updated {yaml_path}: sovereign base_path = {backend_forward}")
    else:
        print(f"[dist_fixup] {yaml_path} is already up to date.")


def _scan_pth_files(sp_dir, label):
    if not os.path.isdir(sp_dir):
        print(f"[dist_fixup] Note: {label} site-packages directory not found at {sp_dir}")
        return
    drive_re = re.compile(r'([A-Za-z]:[\\/][^\r\n;\'"<>|]+)')
    reported = 0
    for fname in os.listdir(sp_dir):
        if not fname.endswith(".pth"):
            continue
        pth_path = os.path.join(sp_dir, fname)
        try:
            with open(pth_path, "r", encoding="utf-8", errors="ignore") as f:
                for line_idx, line in enumerate(f, 1):
                    line_clean = line.strip()
                    if line_clean.startswith("#"):
                        continue
                    for match in drive_re.finditer(line_clean):
                        target_path = match.group(1).rstrip()
                        if not os.path.exists(target_path):
                            print(f"[dist_fixup] [WARNING] Stale absolute path in {label} ({fname}:{line_idx}): {target_path}")
                            reported += 1
        except Exception as e:
            print(f"[dist_fixup] [WARNING] Error reading {pth_path}: {e}")
    if reported == 0:
        print(f"[dist_fixup] Checked {label} site-packages: no stale .pth paths.")


def main():
    tools_dir = os.path.dirname(os.path.abspath(__file__))
    root = os.path.dirname(tools_dir)
    print(f"[dist_fixup] Configuring Sovereign installation at: {root}")

    py313_home = os.path.join(root, "runtime", "python313")
    py313_exe = os.path.join(py313_home, "python.exe")
    py312_home = os.path.join(root, "runtime", "python312")
    backend_cfg = os.path.join(root, "backend", ".venv", "pyvenv.cfg")
    comfy_cfg = os.path.join(root, "ComfyUI", ".venv", "pyvenv.cfg")
    comfy_yaml = os.path.join(root, "ComfyUI", "extra_model_paths.yaml")

    # The API edition (make_dist --api) ships no ComfyUI and no Python 3.12:
    # without the ComfyUI folder those two are not required.
    has_comfy = os.path.isdir(os.path.join(root, "ComfyUI"))
    required = [
        (py313_home, "Python 3.13 runtime directory"),
        (py313_exe, "Python 3.13 executable"),
        (backend_cfg, "Backend venv pyvenv.cfg"),
    ]
    if has_comfy:
        required += [
            (py312_home, "Python 3.12 runtime directory"),
            (comfy_cfg, "ComfyUI venv pyvenv.cfg"),
            (comfy_yaml, "ComfyUI extra_model_paths.yaml"),
        ]

    for path, desc in required:
        if not os.path.exists(path):
            sys.stderr.write(f"[dist_fixup] ERROR: Missing required {desc}: {path}\n")
            return 1

    # 1. Rewrite ROOT/backend/.venv/pyvenv.cfg
    backend_venv_dir = os.path.join(root, "backend", ".venv")
    _fixup_backend_pyvenv(backend_cfg, py313_home, py313_exe, backend_venv_dir)

    # 1b. The wooden-figure baker's venv (runtime/anny, Python 3.13 like the
    # backend's): the same repointing, when the build shipped it.
    anny_dir = os.path.join(root, "runtime", "anny")
    anny_cfg = os.path.join(anny_dir, "pyvenv.cfg")
    if os.path.isfile(anny_cfg):
        _fixup_backend_pyvenv(anny_cfg, py313_home, py313_exe, anny_dir)
        _scan_pth_files(os.path.join(anny_dir, "Lib", "site-packages"), "figure baker (anny)")

    if has_comfy:
        # 2. Rewrite ROOT/ComfyUI/.venv/pyvenv.cfg
        _fixup_comfy_pyvenv(comfy_cfg, py312_home)

        # 3. Rewrite ROOT/ComfyUI/extra_model_paths.yaml
        backend_forward = os.path.join(root, "backend").replace("\\", "/")
        _fixup_comfy_yaml(comfy_yaml, backend_forward)

    # 4. Scan site-packages for *.pth files with non-existent absolute drive paths
    backend_sp = os.path.join(root, "backend", ".venv", "Lib", "site-packages")
    comfy_sp = os.path.join(root, "ComfyUI", ".venv", "Lib", "site-packages")
    _scan_pth_files(backend_sp, "backend")
    if has_comfy:
        _scan_pth_files(comfy_sp, "ComfyUI")

    print("[dist_fixup] Fixup completed successfully.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
