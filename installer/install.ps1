# BlendCap - dependency installer (PowerShell entry point)
#
# install.bat is the launcher Blender uses. This .ps1 exists so that
# helpers.installer_files_present() detects a complete installer and for users
# who prefer to run PowerShell directly. It simply locates Python and delegates
# to bootstrap.py, which holds all cross-platform logic.

$ErrorActionPreference = "Stop"
[Console]::OutputEncoding = [System.Text.Encoding]::UTF8

$InstallerDir = Split-Path -Parent $MyInvocation.MyCommand.Path
$Bootstrap = Join-Path $InstallerDir "bootstrap.py"

Write-Host "======================================================================"
Write-Host "  BlendCap - Open-source dependency installer (PowerShell)"
Write-Host "======================================================================"
Write-Host ""

$py = $null
if ($env:BLENDCAP_PYTHON -and (Test-Path $env:BLENDCAP_PYTHON)) {
    $py = $env:BLENDCAP_PYTHON
}
if (-not $py -and $env:BLENDCAP_DEPS_DIR) {
    $candidate = Join-Path $env:BLENDCAP_DEPS_DIR "venv\Scripts\python.exe"
    if (Test-Path $candidate) { $py = $candidate }
}
if (-not $py) {
    $py = (Get-Command python -ErrorAction SilentlyContinue).Source
}
if (-not $py) {
    $py = (Get-Command py -ErrorAction SilentlyContinue).Source
}
if (-not $py) {
    Write-Host "[BlendCap] ERROR: no Python found. Install Python 3.12 from python.org."
    exit 1
}

Write-Host "[BlendCap] Using Python: $py"
& $py $Bootstrap @args
exit $LASTEXITCODE
