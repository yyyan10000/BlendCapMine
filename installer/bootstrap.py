#!/usr/bin/env python3
"""
BlendCap dependency bootstrapper (open-source build).

This is the missing "one-click dependency installer" for the public source
repository. It is invoked by install.bat / install.sh, which Blender's
"Install Dependencies" button launches with the BLENDCAP_* environment
variables set (see blendcap/operators_pipeline.py).

It reproduces what the paid installer does, using only public resources:
  1. Bootstrap uv (fast Python package manager) if not present.
  2. Provision a managed CPython 3.12 if the system has none (uv does this).
  3. Create <deps>/venv and install requirements.txt, selecting the torch /
     onnxruntime wheel set appropriate for the detected GPU.
  4. Download the public models (YOLO, MoGe, MediaPipe) and the OPTIONAL
     ONNX exports, with mirror fallback and resumable downloads.
  5. Detect the gated SAM 3D Body model: if an HF token is available it is
     downloaded; otherwise the script stops with exact instructions instead
     of pretending success.
  6. Write install_marker.json + the deps revision stamp so the add-on reports
     "Dependencies installed".

Design goals: idempotent, resumable, never writes a success marker unless the
environment is genuinely usable, and never embeds any credential.

Environment variables (all optional except when launched by Blender):
  BLENDCAP_DEPS_DIR        Target dependency folder (default: <addon>/deps)
  BLENDCAP_ADDON_ROOT      Installed add-on root (default: parent of this file)
  BLENDCAP_DEPS_REVISION   Revision stamp to write (default: 1)
  BLENDCAP_GFX_OFF_ACK     "1" if the user accepted installing without the GPU
  BLENDCAP_GPU_PROFILE     Override: cuda128 | dml | cpu | rocm71
  BLENDCAP_PYTHON_TAG      Python tag for the venv (default: 3.12)
  BLENDCAP_UV              Path to a uv executable (otherwise auto-detected)
  BLENDCAP_HF_ENDPOINT     HF endpoint (default: https://hf-mirror.com)
  HF_TOKEN / HUGGING_FACE_HUB_TOKEN   Token for the gated SAM model
  BLENDCAP_SKIP_MODELS     "1" to install only the Python environment
  BLENDCAP_SKIP_ONNX       "1" to skip the optional ONNX export pack
  BLENDCAP_REINSTALL       "1" to rebuild an existing venv from scratch
"""

from __future__ import annotations

import os
import platform
import shutil
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

HERE = Path(__file__).resolve().parent
ADDON_ROOT = Path(os.environ.get("BLENDCAP_ADDON_ROOT", str(HERE.parent))).resolve()

# Self-heal the add-on root. Blender 5.x has two extension layouts:
#   .../extensions/user_default/blendcap              (real source, has requirements.txt)
#   .../extensions/.user/user_default/blendcap        (runtime data: deps/ + presets/)
# Callers (the .bat, or Blender's Install Dependencies button) may point at the
# wrong one. If the given root has no requirements.txt, search for the real one.
def _has_requirements(p: Path) -> bool:
    return (p / "requirements.txt").is_file()

if not _has_requirements(ADDON_ROOT):
    _candidates = []
    _appdata = os.environ.get("APPDATA")
    if _appdata:
        _base = Path(_appdata) / "Blender Foundation" / "Blender"
        if _base.is_dir():
            for _ver in sorted(_base.glob("5.*"), reverse=True):
                _ext = _ver / "extensions"
                _candidates += [
                    _ext / "user_default" / "blendcap",
                    _ext / ".user" / "user_default" / "blendcap",
                ]
    _candidates += [HERE.parent, HERE.parent.parent, HERE.parent.parent / "BlendCapMine-main"]
    for _c in _candidates:
        if _has_requirements(_c):
            print(f"[BlendCap] add-on root auto-corrected: {ADDON_ROOT} -> {_c}")
            ADDON_ROOT = _c.resolve()
            break

DEPS_DIR = Path(os.environ.get("BLENDCAP_DEPS_DIR", str(ADDON_ROOT / "deps"))).resolve()
VENV_DIR = DEPS_DIR / "venv"
CHECKPOINTS = DEPS_DIR / "checkpoints"
REVISION = os.environ.get("BLENDCAP_DEPS_REVISION", "1").strip() or "1"
PY_TAG = os.environ.get("BLENDCAP_PYTHON_TAG", "3.12").strip() or "3.12"
HF_ENDPOINT = os.environ.get("BLENDCAP_HF_ENDPOINT", "https://hf-mirror.com").rstrip("/")

IS_WIN = os.name == "nt"
# Path to the interpreter *inside* VENV_DIR (venv root is already included in
# VENV_DIR, so this must NOT repeat the "venv" component).
PY_REL = r"Scripts\python.exe" if IS_WIN else "bin/python"
UV_EXE_NAME = "uv.exe" if IS_WIN else "uv"
TOOLS_DIR = DEPS_DIR / "_tools"

_LOG_LINE = "=" * 72


def log(msg: str = "") -> None:
    print(msg, flush=True)


def step(title: str) -> None:
    log()
    log(_LOG_LINE)
    log(f"  {title}")
    log(_LOG_LINE)


def fail(msg: str, code: int = 1) -> "None":
    log(f"\n[BlendCap] ERROR: {msg}")
    log("[BlendCap] Install did not complete. Re-run to resume; finished")
    log("[BlendCap] downloads are kept.")
    write_marker("failed", detail=msg)
    sys.exit(code)


def run(cmd, *, check=True, env=None, capture=False):
    log(f"    $ {' '.join(str(c) for c in cmd)}")
    if capture:
        return subprocess.run(
            [str(c) for c in cmd], check=check, env=env,
            text=True, encoding="utf-8", errors="replace",
            stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
    return subprocess.run([str(c) for c in cmd], check=check, env=env)


# ---------------------------------------------------------------------------
# Markers / stamps — the contract the add-on reads back (helpers.py).
# ---------------------------------------------------------------------------
def write_marker(status: str, gpu_type: str = "", extra: str = "",
                 gpu_description: str = "", detail: str = "") -> None:
    import json
    DEPS_DIR.mkdir(parents=True, exist_ok=True)
    marker = {
        "status": status,
        "installer": "blendcap-open-installer",
        "installer_version": "1.1.0",
        "gpu_type": gpu_type,
        "extra": extra,
        "gpu_description": gpu_description,
        "python_tag": PY_TAG,
        "deps_revision": REVISION,
        "platform": platform.system(),
        "updated": time.strftime("%Y-%m-%d %H:%M:%S"),
    }
    if detail:
        marker["detail"] = detail
    # utf-8 (no BOM): read_install_marker() handles either, but plain is safest.
    with open(DEPS_DIR / "install_marker.json", "w", encoding="utf-8") as f:
        json.dump(marker, f, indent=2, ensure_ascii=False)
        f.write("\n")
    log(f"    wrote {DEPS_DIR / 'install_marker.json'} (status={status})")


def write_stamp() -> None:
    # helpers.deps_stamp_path() = dirname(dirname(<deps>/venv/Scripts/python.exe))
    #                          = <deps>/venv/blendcap_deps_revision.txt
    p = VENV_DIR / "blendcap_deps_revision.txt"
    try:
        VENV_DIR.mkdir(parents=True, exist_ok=True)
        p.write_text(REVISION + "\n", encoding="utf-8")
        log(f"    wrote {p}")
    except OSError as e:
        fail(f"Could not write deps revision stamp: {e}")


# ---------------------------------------------------------------------------
# GPU detection — mirrors helpers.separate_card_state() semantics.
# ---------------------------------------------------------------------------
def detect_gpu() -> dict:
    """Return {vendor, description, nvidia}. Best-effort, no hard failure."""
    info = {"vendor": "unknown", "description": "Unknown / not detected",
            "nvidia": False}
    if IS_WIN:
        try:
            out = subprocess.run(
                ["powershell", "-NoProfile", "-Command",
                 "Get-CimInstance Win32_VideoController | "
                 "ForEach-Object { $_.Name }"],
                capture_output=True, text=True, timeout=30).stdout
            names = [n.strip() for n in out.splitlines() if n.strip()]
            for n in names:
                if "nvidia" in n.lower():
                    info.update(vendor="nvidia", description=n, nvidia=True)
                    return info
            for n in names:
                low = n.lower()
                if any(k in low for k in ("radeon", "amd", "arc", "intel")):
                    info.update(vendor="amd-intel", description=n)
                    return info
            if names:
                info["description"] = names[0]
        except Exception:
            pass
    else:
        try:
            out = subprocess.run(["lspci"], capture_output=True, text=True,
                                 timeout=30).stdout
            low = out.lower()
            if "nvidia" in low:
                info.update(vendor="nvidia", description="NVIDIA (lspci)",
                            nvidia=True)
            elif "amd" in low or "radeon" in low:
                info["vendor"] = "amd"
        except Exception:
            pass
    return info


def choose_profile(gpu: dict) -> tuple[str, str, str]:
    """Return (profile, gpu_type, gpu_description)."""
    forced = os.environ.get("BLENDCAP_GPU_PROFILE", "").strip().lower()
    if forced in ("cuda128", "dml", "cpu", "rocm71"):
        mapping = {
            "cuda128": ("cuda128", "nvidia", "NVIDIA (CUDA 12.8, forced)"),
            "dml": ("dml", "amd-intel-win", "AMD/Intel (DirectML, forced)"),
            "cpu": ("cpu", "cpu-linux" if not IS_WIN else "cpu-win",
                    "CPU only (forced)"),
            "rocm71": ("rocm71", "rocm", "AMD (ROCm 7.1, forced)"),
        }
        return mapping[forced]
    if gpu["nvidia"]:
        return "cuda128", "nvidia", gpu["description"] + " (CUDA 12.8)"
    if IS_WIN and gpu["vendor"] == "amd-intel":
        return "dml", "amd-intel-win", gpu["description"] + " (DirectML)"
    return ("cpu", "cpu-win" if IS_WIN else "cpu-linux",
            (gpu["description"] + " (CPU only)"))


# ---------------------------------------------------------------------------
# uv bootstrap
# ---------------------------------------------------------------------------
def find_uv() -> Path | None:
    override = os.environ.get("BLENDCAP_UV", "").strip()
    if override and Path(override).is_file():
        return Path(override)
    local = TOOLS_DIR / UV_EXE_NAME
    if local.is_file():
        return local
    which = shutil.which("uv")
    return Path(which) if which else None


def bootstrap_uv() -> Path:
    step("Phase 1/5  Locate or download uv")
    uv = find_uv()
    if uv:
        log(f"    uv found: {uv}")
        try:
            log("    " + subprocess.run(
                [str(uv), "--version"], capture_output=True, text=True,
                check=True).stdout.strip())
        except Exception:
            pass
        return uv

    TOOLS_DIR.mkdir(parents=True, exist_ok=True)
    if IS_WIN:
        asset = "uv-x86_64-pc-windows-msvc.zip"
    elif platform.machine().lower() in ("arm64", "aarch64"):
        asset = "uv-aarch64-unknown-linux-musl.tar.gz" if sys.platform.startswith("linux") \
            else "uv-aarch64-apple-darwin.tar.gz"
    else:
        asset = "uv-x86_64-unknown-linux-musl.tar.gz" if sys.platform.startswith("linux") \
            else "uv-x86_64-apple-darwin.tar.gz"
    url = "https://github.com/astral-sh/uv/releases/latest/download/" + asset
    archive = TOOLS_DIR / asset
    log(f"    downloading {url}")
    try:
        with urllib.request.urlopen(url, timeout=180) as r, open(archive, "wb") as f:
            shutil.copyfileobj(r, f)
    except Exception as e:
        fail(f"Could not download uv: {e}")
    try:
        if archive.name.endswith(".zip"):
            import zipfile
            with zipfile.ZipFile(archive) as z:
                z.extractall(TOOLS_DIR)
        else:
            import tarfile
            with tarfile.open(archive) as t:
                t.extractall(TOOLS_DIR)
    except Exception as e:
        fail(f"Could not extract uv: {e}")
    uv = TOOLS_DIR / UV_EXE_NAME
    if not uv.is_file():
        # unpacked into a versioned folder on some tarballs — find it
        matches = list(TOOLS_DIR.rglob(UV_EXE_NAME))
        if not matches:
            fail("uv extracted but executable not found")
        uv = matches[0]
    if not IS_WIN:
        uv.chmod(0o755)
    log(f"    uv ready: {uv}")
    return uv


# ---------------------------------------------------------------------------
# git for uv's `git+https://...` requirements
# ---------------------------------------------------------------------------
def ensure_git_on_path() -> str:
    """Return a PATH string that includes a git.exe/git binary.

    uv needs a real `git` on PATH to resolve `moge @ git+https://...`.
    A double-clicked .bat inherits the user's PATH, which on some Windows
    setups has no git even though a portable copy exists elsewhere. Locate
    one and prepend its directory so subprocesses can find it.
    """
    if shutil.which("git"):
        return os.environ.get("PATH", "")

    candidates = []
    if IS_WIN:
        candidates += [
            r"C:\Program Files\Git\cmd",
            r"C:\Program Files\Git\bin",
            r"C:\Program Files (x86)\Git\cmd",
            r"C:\Users\Administrator\AppData\Local\Programs\Git\cmd",
        ]
    for base in (
        os.environ.get("LOCALAPPDATA", ""),
        os.environ.get("USERPROFILE", ""),
        str(Path.home()),
    ):
        if not base:
            continue
        candidates += [
            os.path.join(base, ".workbuddy", "binaries", "PortableGit"),
            os.path.join(base, "WorkBuddy", "resources", "vendor", "PortableGit"),
        ]
    # Also search any drive roots the WorkBuddy app may live on (Y:, etc.).
    for drive in ("Y:", "C:", "D:", "E:", "Z:"):
        candidates += [
            drive + os.sep + "wb\\WorkBuddy\\resources\\vendor\\PortableGit",
        ]

    git_name = "git.exe" if IS_WIN else "git"
    extra_dirs = []
    seen = set()
    for base in candidates:
        if not base or base in seen:
            continue
        seen.add(base)
        # git may sit at the root, in cmd/, or in mingw64/bin/ / usr/bin/.
        for sub in ("", "cmd", "bin", "mingw64\\bin", "usr\\bin"):
            d = os.path.join(base, sub) if sub else base
            if (Path(d) / git_name).is_file() and d not in extra_dirs:
                extra_dirs.append(d)

    if not extra_dirs:
        log("    WARNING: no git.exe found; git+ requirements may fail")
        return os.environ.get("PATH", "")

    log(f"    using git from: {extra_dirs[0]}")
    return os.pathsep.join(extra_dirs) + os.pathsep + os.environ.get("PATH", "")


# ---------------------------------------------------------------------------
# venv + requirements
# ---------------------------------------------------------------------------
def requirements_for_profile(profile: str) -> Path:
    """Write a profile-specific requirements file next to the base one."""
    src = ADDON_ROOT / "requirements.txt"
    if not src.is_file():
        fail(f"requirements.txt not found at {src}")
    lines = src.read_text(encoding="utf-8").splitlines()

    torch_lines = {
        "cuda128": [
            "--extra-index-url https://download.pytorch.org/whl/cu128",
            "torch==2.7.1+cu128",
            "torchvision==0.22.1+cu128",
            "torchaudio==2.11.0+cu128",
            "onnxruntime-gpu==1.26.0",
        ],
        "rocm71": [
            "--extra-index-url https://download.pytorch.org/whl/rocm7.1",
            "torch==2.10.0+rocm7.1",
            "torchvision==0.25.0+rocm7.1",
            "torchaudio==2.10.0+rocm7.1",
            "onnxruntime==1.26.0",
        ],
        "dml": [
            "torch==2.4.1",
            "torchvision==0.19.1",
            "torch-directml==0.2.5.dev240914",
            "onnxruntime-directml==1.24.4",
        ],
        "cpu": [
            "torch==2.6.0",
            "torchvision==0.21.0",
            "torchaudio==2.11.0",
            "onnxruntime==1.26.0",
        ],
    }[profile]

    out: list[str] = []
    skipped_block = False
    for line in lines:
        s = line.strip()
        if s.startswith("--extra-index-url") or s.startswith("torch==") or \
           s.startswith("torchvision==") or s.startswith("torchaudio==") or \
           s.startswith("torch-directml==") or s.startswith("onnxruntime"):
            if not skipped_block:
                out.extend(torch_lines)
                skipped_block = True
            continue
        out.append(line)
    dst = DEPS_DIR / f"requirements.{profile}.txt"
    DEPS_DIR.mkdir(parents=True, exist_ok=True)
    dst.write_text("\n".join(out) + "\n", encoding="utf-8")
    log(f"    wrote profile requirements: {dst}")
    return dst


# git+https dependencies that some environments cannot clone (proxy 502 /
# no git on PATH). We fetch the same pinned commits via codeload (plain HTTP
# tarball, far more reliable in CN networks) and install them from local
# paths. Order matters: utils3d and pipeline are pulled in by MoGe's own
# pyproject, so we vendor them first and patch MoGe's pyproject to point at
# the local copies before handing everything to pip.
_GIT_VENDORED = {
    "utils3d": ("EasternJournalist/utils3d",
                "3fab839f0be9931dac7c8488eb0e1600c236e183"),
    "pipeline": ("EasternJournalist/pipeline",
                 "866f059d2a05cde05e4a52211ec5051fd5f276d6"),
    "moge": ("microsoft/MoGe",
             "07444410f1e33f402353b99d6ccd26bd31e469e8"),
}


def _fetch_github_tarball(repo: str, commit: str, dest: Path) -> Path:
    """Download one pinned commit as a tarball and return the unpacked root."""
    marker = dest / f".{commit}.ok"
    roots = [p for p in dest.iterdir() if p.is_dir()] if dest.exists() else []
    if marker.is_file() and roots:
        return roots[0]
    dest.mkdir(parents=True, exist_ok=True)
    archive = dest / "src.tar.gz"
    url = f"https://codeload.github.com/{repo}/tar.gz/{commit}"
    log(f"    fetching {repo} @ {commit[:8]} from codeload")
    with urllib.request.urlopen(url, timeout=180) as r, open(archive, "wb") as f:
        shutil.copyfileobj(r, f)
    import tarfile
    with tarfile.open(archive) as t:
        t.extractall(dest)
    archive.unlink(missing_ok=True)
    roots = [p for p in dest.iterdir() if p.is_dir()]
    if not roots:
        fail(f"tarball for {repo} had no top-level folder")
    marker.write_text(commit, encoding="utf-8")
    return roots[0]


def vendor_git_requirements(req: Path) -> Path:
    """Replace git+ requirements with locally vendored source trees.

    Returns the path to a requirements file with no git+ URLs. If anything
    fails, returns the original `req` so the normal git-based path is tried.
    """
    text = req.read_text(encoding="utf-8")
    if "git+https://" not in text:
        return req

    step("Phase 2b/5  Vendor git-based requirements from codeload")
    src_root = TOOLS_DIR / "git_vendor"
    try:
        roots = {}
        for name, (repo, commit) in _GIT_VENDORED.items():
            roots[name] = _fetch_github_tarball(repo, commit, src_root / name)

        # Patch MoGe's pyproject to use the local utils3d / pipeline trees.
        # Both are declared as `pkg @ git+https://...` in its dependencies.
        pp = roots["moge"] / "pyproject.toml"
        if pp.is_file():
            ptext = pp.read_text(encoding="utf-8")
            u_dir = roots["utils3d"].as_posix()
            p_dir = roots["pipeline"].as_posix()
            import re
            ptext = re.sub(
                r'"utils3d\s*@\s*git\+https://[^"]+"',
                f'"utils3d @ file:///{u_dir.lstrip(chr(47))}"', ptext)
            ptext = re.sub(
                r'"pipeline\s*@\s*git\+https://[^"]+"',
                f'"pipeline @ file:///{p_dir.lstrip(chr(47))}"', ptext)
            pp.write_text(ptext, encoding="utf-8")
            log("    patched MoGe pyproject to use local utils3d/pipeline")

        # Rewrite the top-level requirements: moge line -> local path;
        # drop any stray utils3d/pipeline git lines (MoGe brings them in).
        out_lines = []
        for line in text.splitlines():
            stripped = line.strip()
            if stripped.startswith("moge @ git+") or stripped.startswith("git+") and "MoGe" in stripped:
                out_lines.append(f"moge @ file:///{roots['moge'].as_posix().lstrip('/')}")
                continue
            if "git+https://" in stripped and (
                    "utils3d" in stripped or "pipeline" in stripped):
                continue
            out_lines.append(line)
        vendored_req = DEPS_DIR / "requirements.local.txt"
        vendored_req.write_text("\n".join(out_lines) + "\n", encoding="utf-8")
        log("    all git+ requirements vendored locally; no git clone needed")
        return vendored_req
    except Exception as e:
        log(f"    WARNING: could not vendor git requirements ({e});")
        log("    falling back to git-based install")
        return req


def ensure_venv(uv: Path, req: Path) -> Path:
    step("Phase 2/5  Create Python 3.12 venv and install packages")
    py = VENV_DIR / PY_REL
    reinstall = os.environ.get("BLENDCAP_REINSTALL", "0") == "1"
    if reinstall and VENV_DIR.exists():
        log("    BLENDCAP_REINSTALL=1 — removing existing venv")
        shutil.rmtree(VENV_DIR, ignore_errors=True)

    if py.is_file():
        log(f"    venv already present: {py}")
    else:
        log(f"    creating venv at {VENV_DIR} (Python {PY_TAG})")
        env = os.environ.copy()
        env["UV_PYTHON_INSTALL_DIR"] = str(TOOLS_DIR / "python")
        try:
            run([uv, "venv", "--python", PY_TAG, str(VENV_DIR)], env=env)
        except subprocess.CalledProcessError:
            log("    --python 3.12 unavailable; asking uv to download it")
            run([uv, "python", "install", PY_TAG,
                 "--install-dir", str(TOOLS_DIR / "python")])
            run([uv, "venv", "--python", PY_TAG, str(VENV_DIR)], env=env)
    if not py.is_file():
        fail("venv Python was not created: " + str(py))

    # Turn git+ requirements into local sources so no git clone is needed.
    # This survives CN networks where github.com clone is often blocked,
    # while codeload tarballs remain reachable.
    install_req = vendor_git_requirements(req)

    log("    installing requirements (this is the large step, be patient)")
    env = os.environ.copy()
    env["UV_PYTHON_INSTALL_DIR"] = str(TOOLS_DIR / "python")
    # Keep git on PATH as a fallback for any git+ line we could not vendor.
    env["PATH"] = ensure_git_on_path()
    # unsafe-best-match lets uv resolve packages such as iopath that exist
    # on PyPI but not on the PyTorch CUDA index; without it resolution fails.
    try:
        run([uv, "pip", "install", "--index-strategy", "unsafe-best-match",
             "--python", str(py), "-r", str(install_req)], env=env)
    except subprocess.CalledProcessError as e:
        fail(f"pip install failed (exit {e.returncode}). Check the log above.")

    # Verify the imports the add-on relies on.
    check = subprocess.run(
        [str(py), "-c",
         "import torch, onnxruntime, cv2, mediapipe, ultralytics, "
         "huggingface_hub, moge; print('OK', torch.__version__)"],
        capture_output=True, text=True)
    if check.returncode != 0:
        log("    WARNING: import check failed; details:")
        log("    " + (check.stdout + check.stderr).strip().replace("\n", "\n    "))
        fail("installed packages failed the import check")
    log("    " + check.stdout.strip())
    return py


# ---------------------------------------------------------------------------
# Models — delegate to download_models.py (shared with the add-on itself).
# ---------------------------------------------------------------------------
def install_models(py: Path) -> bool:
    step("Phase 3/5  Download models")
    if os.environ.get("BLENDCAP_SKIP_MODELS", "0") == "1":
        log("    BLENDCAP_SKIP_MODELS=1 — skipping model downloads")
        return False
    dl = HERE / "download_models.py"
    if not dl.is_file():
        fail("download_models.py is missing from installer/")
    env = os.environ.copy()
    env["HF_ENDPOINT"] = HF_ENDPOINT
    env["BLENDCAP_CHECKPOINTS"] = str(CHECKPOINTS)
    env["PYTHONIOENCODING"] = "utf-8"
    cmd = [str(py), str(dl), "--project-root", str(ADDON_ROOT),
           "--checkpoints-dir", str(CHECKPOINTS)]
    if os.environ.get("BLENDCAP_SKIP_ONNX", "0") == "1":
        cmd.append("--skip-onnx")
    token = os.environ.get("HF_TOKEN") or os.environ.get("HUGGING_FACE_HUB_TOKEN")
    if token:
        cmd += ["--hf-token", token]
    result = run(cmd, env=env, check=False)
    if result.returncode != 0:
        fail("model download did not complete (see the messages above)")
    return True


# ---------------------------------------------------------------------------
# Main
# ---------------------------------------------------------------------------
def main() -> None:
    log(_LOG_LINE)
    log("  BlendCap - open-source dependency installer")
    log(_LOG_LINE)
    log(f"    addon root : {ADDON_ROOT}")
    log(f"    deps dir   : {DEPS_DIR}")
    log(f"    checkpoints: {CHECKPOINTS}")
    log(f"    revision   : {REVISION}")
    if not ADDON_ROOT.is_dir():
        fail(f"Add-on root does not exist: {ADDON_ROOT}")
    DEPS_DIR.mkdir(parents=True, exist_ok=True)
    CHECKPOINTS.mkdir(parents=True, exist_ok=True)
    write_marker("running")

    gpu = detect_gpu()
    profile, gpu_type, gpu_desc = choose_profile(gpu)
    log(f"    GPU detected: {gpu['description']} -> profile={profile}")
    log(f"    recording: gpu_type={gpu_type}, extra="
        f"{'cuda' if profile=='cuda128' else 'directml' if profile=='dml' else 'rocm' if profile=='rocm71' else 'mps'}")

    req = requirements_for_profile(profile)
    uv = bootstrap_uv()
    py = ensure_venv(uv, req)
    models_ok = install_models(py)

    if not models_ok:
        log()
        log("    Python environment is installed, but models were skipped.")
        log("    Re-run without BLENDCAP_SKIP_MODELS once HF access is ready.")
        write_marker("partial", gpu_type=gpu_type,
                     extra="cuda" if profile == "cuda128" else "mps",
                     gpu_description=gpu_desc,
                     detail="Python environment ready; model download skipped")
        log()
        log("INSTALL COMPLETE (environment only) - models pending")
        return

    extra = ("cuda" if profile == "cuda128"
             else "rocm" if profile == "rocm71"
             else "directml" if profile == "dml" else "mps")
    write_stamp()
    write_marker("success", gpu_type=gpu_type, extra=extra,
                 gpu_description=gpu_desc)
    log()
    log(_LOG_LINE)
    log("  INSTALL COMPLETE - BlendCap is ready")
    log(_LOG_LINE)
    log("    Restart Blender, then open BlendCap -> Setup.")
    log("    If Preferences still shows 'not installed', set")
    log(f"    Dependencies folder to: {DEPS_DIR}")
    log("")


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        log("\n[BlendCap] Interrupted. Re-run to resume.")
        write_marker("interrupted")
        sys.exit(130)
