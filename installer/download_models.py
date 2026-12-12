#!/usr/bin/env python3
"""
BlendCap model downloader.

Downloads the public model assets into <checkpoints-dir> with resumable
transfers and an endpoint fallback (official Hugging Face -> BLENDCAP_HF_ENDPOINT
mirror). The SAM 3D Body checkpoint is fetched from Meta's official ModelScope
mirror, which is byte-identical to the gated Hugging Face weights but needs no
HF account or token. If that mirror is unreachable, the script falls back to
the gated HF repository and explains how to grant access when no token is
present, so the caller never writes a false "success" marker.

Also used directly by the add-on for a one-time ONNX backbone pre-flight:
    python download_models.py --project-root <addon> --checkpoints-dir <ckpt> \
        --ensure-backbone-onnx
"""

from __future__ import annotations

import argparse
import os
import shutil
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

HERE = Path(__file__).resolve().parent
DEFAULT_ENDPOINTS = [
    os.environ.get("BLENDCAP_HF_ENDPOINT", "https://hf-mirror.com").rstrip("/"),
    "https://huggingface.co",
]
CHUNK = 1 << 20  # 1 MiB
USER_AGENT = "BlendCap-OpenInstaller/1.1.0 (+https://github.com/yyyan10000/BlendCapMine)"

# Meta's own account ("AI at Meta") publishes the SAM 3D Body weights on
# ModelScope. They are byte-identical to the gated HF repo but ungated, so no
# Hugging Face account, license form or token is required. Verified 2026-12-12:
# model.ckpt (2.1 GB) and assets/mhr_model.pt (696 MB) both return HTTP 206
# with Range and need no Authorization header.
MODELSCOPE_SAM = ("https://www.modelscope.cn/api/v1/models/"
                  "facebook/sam-3d-body-dinov3/repo?Revision=master&FilePath=")


def log(msg: str = "") -> None:
    print(msg, flush=True)


def human(n: int) -> str:
    for unit in ("B", "KB", "MB", "GB"):
        if n < 1024:
            return f"{n:.1f}{unit}"
        n /= 1024.0
    return f"{n:.1f}TB"


def http_get(url: str, dest: Path, token: str = "",
             resume: bool = True, timeout: int = 120) -> bool:
    """Download url -> dest with Range resume. Writes to .part first."""
    dest.parent.mkdir(parents=True, exist_ok=True)
    part = Path(str(dest) + ".part")
    start = part.stat().st_size if (resume and part.is_file()) else 0
    headers = {"User-Agent": USER_AGENT}
    if token:
        headers["Authorization"] = f"Bearer {token}"
    if start:
        headers["Range"] = f"bytes={start}-"

    log(f"      GET {url}")
    if start:
        log(f"      resuming from {human(start)}")
    req = urllib.request.Request(url, headers=headers)
    try:
        resp = urllib.request.urlopen(req, timeout=timeout)
    except urllib.error.HTTPError as e:
        log(f"      HTTP {e.code} for {url}")
        return False
    except Exception as e:
        log(f"      connection error: {e}")
        return False

    mode = "ab" if start and resp.status in (200, 206) else "wb"
    if mode == "wb":
        start = 0
    total = resp.headers.get("Content-Length")
    total = int(total) + start if total else None
    done = start
    t0 = time.time()
    try:
        with open(part, mode) as f:
            while True:
                buf = resp.read(CHUNK)
                if not buf:
                    break
                f.write(buf)
                done += len(buf)
                if total and done % (CHUNK * 16) == 0:
                    pct = done * 100 / total
                    log(f"      {human(done)}/{human(total)} ({pct:.0f}%)")
    except Exception as e:
        log(f"      download interrupted ({e}); .part kept for resume")
        return False
    finally:
        resp.close()

    # A 200 response to a Range request can mean the server ignored Range and
    # did a full send — mode 'wb' already reset start, so we are consistent.
    if part.stat().st_size == 0:
        log("      empty response; not replacing destination")
        return False
    shutil.move(str(part), str(dest))
    log(f"      saved {dest} ({human(dest.stat().st_size)} in "
        f"{time.time() - t0:.0f}s)")
    return True


def try_endpoints(path: str, dest: Path, token: str = "",
                  resume: bool = True) -> bool:
    for ep in DEFAULT_ENDPOINTS:
        url = f"{ep}/{path}"
        if http_get(url, dest, token=token, resume=resume):
            return True
        log(f"      endpoint {ep} failed; trying next if available")
    return False


def verify(dest: Path, min_bytes: int = 1) -> bool:
    ok = dest.is_file() and dest.stat().st_size >= min_bytes
    if ok:
        log(f"      already present: {dest} ({human(dest.stat().st_size)})")
    return ok


def download_public_models(ckpt: Path, skip_onnx: bool) -> bool:
    """YOLO + MoGe (public). Returns False on hard failure."""
    ok = True

    log("\n  [1/4] YOLO11m-pose detector (public, ~42 MB)")
    yolo = ckpt / "yolo" / "yolo11m-pose.pt"
    if not verify(yolo, 1024 * 1024):
        releases = [
            "https://github.com/ultralytics/assets/releases/download/"
            "v8.4.0/yolo11m-pose.pt",
            "https://github.com/ultralytics/assets/releases/download/"
            "v8.3.0/yolo11m-pose.pt",
        ]
        y = None
        for url in releases:
            if http_get(url, yolo, resume=True):
                y = url
                break
        if not y:
            log("      ERROR: could not download YOLO weights")
            ok = False

    log("\n  [2/4] MoGe-2 focal-length model (public, ~140 MB)")
    # The original HF repo referenced by the code (Ruicheng/moge-2-vits-normal)
    # currently exposes no model.pt on the mirrors, while the official
    # microsoft/MoGe-2-vits-normal mirror carries the identical weights. Try
    # several known-good sources; the file always lands at the path the add-on
    # checks (<checkpoints>/moge-2-vits-normal/model.pt).
    moge = ckpt / "moge-2-vits-normal" / "model.pt"
    if not verify(moge, 1024 * 1024):
        moge_sources = [
            "microsoft/MoGe-2-vits-normal/resolve/main/model.pt",
            "microsoft/moge-2-vits-normal/resolve/main/model.pt",
            "Ruicheng/moge-2-vits-normal/resolve/main/model.pt",
        ]
        got = False
        for src in moge_sources:
            if try_endpoints(src, moge):
                got = True
                break
        if not got:
            log("      WARNING: MoGe checkpoint unavailable; body capture still")
            log("      runs but focal-length estimation will be less accurate.")

    log("\n  [3/4] MediaPipe face models (downloaded on first face capture)")
    log("      nothing to do now — handled automatically by MediaPipe")

    log("\n  [4/4] ONNX exports (OPTIONAL, non-NVIDIA backends only)")
    if skip_onnx:
        log("      skipped (BLENDCAP_SKIP_ONNX / --skip-onnx)")
    else:
        onnx_files = [
            ("Blendcap/blendcap-onnx-exports/resolve/main/yolo11m_pose.onnx",
             "yolo11m_pose.onnx", 1024 * 1024),
            ("Blendcap/blendcap-onnx-exports/resolve/main/backbone_dinov3_fp16.onnx",
             "backbone_dinov3_fp16.onnx", 1024 * 1024),
            ("Blendcap/blendcap-onnx-exports/resolve/main/backbone_dinov3_fp16.onnx_data",
             "backbone_dinov3_fp16.onnx_data", 1024 * 1024),
            ("Blendcap/blendcap-onnx-exports/resolve/main/moge_s_encoder_fp16.onnx",
             "moge_s_encoder_fp16.onnx", 1024 * 1024),
        ]
        for path, name, minimum in onnx_files:
            dest = ckpt / "onnx" / name
            if not verify(dest, minimum):
                if not try_endpoints(path, dest):
                    log(f"      WARNING: optional {name} unavailable; only needed")
                    log("      for CPU / DirectML / ORT capture backends.")
    return ok


def sha256_of(path: Path) -> str:
    import hashlib
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(8 * 1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


# SHA256 values published by ModelScope for Meta's official mirror. The file
# sizes and ckpt hash were cross-checked against the upstream HF repository;
# they are byte-identical weights. A mismatch means a bad/corrupt transfer.
SAM_MS_SHA256 = {
    "model.ckpt": "b5a2f9d305dd02626b967aa2e86021fba07065df66ce7a7e00ffb9664f150abf",
    "assets/mhr_model.pt": "352e271a6c42729c68554ceaea0c955e866970160c31e35506d782dc0f7377bc",
}


def download_sam_from_modelscope(ckpt: Path, files) -> bool:
    """Try Meta's ungated ModelScope mirror first (no HF account/token)."""
    log("      source: ModelScope (Meta official mirror, no token needed)")
    for ms_path, rel, minimum in files:
        dest = ckpt / rel
        if verify(dest, minimum):
            continue
        url = MODELSCOPE_SAM + ms_path
        if not http_get(url, dest, resume=True):
            log(f"      ModelScope failed for {rel}")
            return False
        expected = SAM_MS_SHA256.get(ms_path)
        if expected:
            actual = sha256_of(dest)
            if actual != expected:
                log(f"      ERROR: SHA256 mismatch for {rel}")
                log(f"        expected {expected}")
                log(f"        actual   {actual}")
                log("      deleting corrupt file; re-run to download again")
                dest.unlink(missing_ok=True)
                return False
            log(f"      SHA256 verified for {rel}")
    return True


def download_gated_sam(ckpt: Path, token: str) -> bool:
    """SAM 3D Body — prefer ungated ModelScope, fall back to gated HF."""
    log("\n  MODEL: Meta SAM 3D Body (sam-3d-body-dinov3)")
    # (modelscope FilePath, destination relative path, minimum size)
    files = [
        ("model.ckpt", "sam-3d-body-dinov3/model.ckpt", 10 * 1024 * 1024),
        ("model_config.yaml", "sam-3d-body-dinov3/model_config.yaml", 100),
        ("assets/mhr_model.pt", "sam-3d-body-dinov3/assets/mhr_model.pt",
         1024 * 1024),
    ]
    already = all(verify(ckpt / rel, minimum) for _, rel, minimum in files)
    if already:
        log("      SAM 3D Body already present — skipping")
        return True

    # Primary route: Meta's own ModelScope mirror — no license form, no token.
    if download_sam_from_modelscope(ckpt, files):
        log("      SAM 3D Body downloaded from ModelScope (no HF token needed)")
        return True

    log("      ModelScope mirror unavailable; falling back to gated Hugging Face.")
    if not token:
        log()
        log("      The SAM 3D Body checkpoint is GATED. To download it you must:")
        log("        1. Create a free account at https://huggingface.co")
        log("        2. Open https://huggingface.co/facebook/sam-3d-body-dinov3")
        log("           and ACCEPT the Meta SAM License (needs your login).")
        log("        3. Create a read token: https://huggingface.co/settings/tokens")
        log("        4. Re-run the installer with the token, e.g.:")
        log("             set HF_TOKEN=hf_xxxxxxxxxxxx")
        log("             installer\\install.bat")
        log("        (On Linux/macOS: export HF_TOKEN=hf_xxxxxxxxxxxx)")
        log()
        log("      Everything else is installed; re-run after granting access")
        log("      and the download resumes automatically.")
        return False

    log("      HF token supplied — downloading with authorisation")
    ok = True
    for ms_path, rel, minimum in files:
        dest = ckpt / rel
        if verify(dest, minimum):
            continue
        hf_path = ("facebook/sam-3d-body-dinov3/resolve/main/" + ms_path)
        if not try_endpoints(hf_path, dest, token=token):
            log(f"      ERROR: failed to download {rel}")
            log("      Check that your token is valid AND you accepted the license.")
            ok = False
    return ok


def ensure_backbone(ckpt: Path, token: str) -> bool:
    """One-time ONNX backbone pre-flight used by the add-on at capture time."""
    dest = ckpt / "onnx" / "backbone_dinov3_fp16.onnx"
    if verify(dest, 1024 * 1024) and verify(
            Path(str(dest) + "_data"), 1024 * 1024):
        log("      ONNX backbone already present")
        return True
    for path, name in [
        ("Blendcap/blendcap-onnx-exports/resolve/main/backbone_dinov3_fp16.onnx",
         "backbone_dinov3_fp16.onnx"),
        ("Blendcap/blendcap-onnx-exports/resolve/main/backbone_dinov3_fp16.onnx_data",
         "backbone_dinov3_fp16.onnx_data"),
    ]:
        if not verify(ckpt / "onnx" / name, 1024 * 1024):
            if not try_endpoints(path, ckpt / "onnx" / name, token=token):
                return False
    return True


def main() -> int:
    ap = argparse.ArgumentParser(description="BlendCap model downloader")
    ap.add_argument("--project-root", default=str(HERE.parent))
    ap.add_argument("--checkpoints-dir", default="")
    ap.add_argument("--hf-token", default=os.environ.get("HF_TOKEN") or
                    os.environ.get("HUGGING_FACE_HUB_TOKEN", ""))
    ap.add_argument("--skip-onnx", action="store_true")
    ap.add_argument("--ensure-backbone-onnx", action="store_true")
    ap.add_argument("--public-only", action="store_true",
                    help="download only public models, skip the gated SAM model")
    args = ap.parse_args()

    if args.checkpoints_dir:
        ckpt = Path(args.checkpoints_dir).resolve()
    else:
        ckpt = Path(os.environ.get("BLENDCAP_CHECKPOINTS",
                                   str(Path(args.project_root) / "checkpoints")))
        ckpt = ckpt.resolve()
    ckpt.mkdir(parents=True, exist_ok=True)

    log("=" * 72)
    log("  BlendCap model downloader")
    log("=" * 72)
    log(f"    checkpoints: {ckpt}")
    log(f"    endpoint   : {DEFAULT_ENDPOINTS[0]}")

    if args.ensure_backbone_onnx:
        return 0 if ensure_backbone(ckpt, args.hf_token) else 1

    public_ok = download_public_models(ckpt, args.skip_onnx)
    if args.public_only:
        return 0 if public_ok else 1

    gated_ok = download_gated_sam(ckpt, args.hf_token)
    if not public_ok:
        log("\nERROR: one or more public models failed to download.")
        return 1
    if not gated_ok:
        log("\nINCOMPLETE: gated SAM model not available. See instructions above.")
        return 2
    log("\nAll models downloaded.")
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except KeyboardInterrupt:
        log("\nInterrupted; partial files are kept as .part for resume.")
        sys.exit(130)
