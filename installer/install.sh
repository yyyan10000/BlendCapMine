#!/usr/bin/env bash
# BlendCap - dependency installer (Linux / macOS entry point)
# Blender launches this via install.sh from a visible terminal.

set -o pipefail

INSTALLER_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
BOOTSTRAP="$INSTALLER_DIR/bootstrap.py"

echo "======================================================================"
echo "  BlendCap - Open-source dependency installer (Linux/macOS)"
echo "======================================================================"
echo ""

BOOTSTRAP_PY=""

if [ -n "${BLENDCAP_PYTHON:-}" ] && [ -x "$BLENDCAP_PYTHON" ]; then
    BOOTSTRAP_PY="$BLENDCAP_PYTHON"
elif [ -n "${BLENDCAP_DEPS_DIR:-}" ] && [ -x "$BLENDCAP_DEPS_DIR/venv/bin/python" ]; then
    BOOTSTRAP_PY="$BLENDCAP_DEPS_DIR/venv/bin/python"
elif [ -x "$INSTALLER_DIR/_tools/python/cpython-3.12-linux-x86_64-none/bin/python3" ]; then
    BOOTSTRAP_PY="$INSTALLER_DIR/_tools/python/cpython-3.12-linux-x86_64-none/bin/python3"
elif command -v python3 >/dev/null 2>&1; then
    BOOTSTRAP_PY="$(command -v python3)"
elif command -v python >/dev/null 2>&1; then
    BOOTSTRAP_PY="$(command -v python)"
fi

if [ -z "$BOOTSTRAP_PY" ]; then
    echo "[BlendCap] ERROR: no Python found. Install Python 3.12 first."
    exit 1
fi

echo "[BlendCap] Using Python: $BOOTSTRAP_PY"
echo ""

# Flatpak Blender runs this on the host through flatpak-spawn; the host env
# is already cleaned by the add-on. Nothing else special is needed here.
"$BOOTSTRAP_PY" "$BOOTSTRAP" "$@"
status=$?

echo ""
echo "======================================================================"
echo "  BlendCap installer finished (exit $status)."
echo "======================================================================"
exit "$status"
