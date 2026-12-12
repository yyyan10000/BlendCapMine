@echo off
setlocal EnableExtensions EnableDelayedExpansion
chcp 65001 >nul 2>&1
title BlendCap - Dependency Installer

echo ======================================================================
echo   BlendCap - Open-source dependency installer (Windows)
echo ======================================================================
echo.

set "INSTALLER_DIR=%~dp0"
if "%INSTALLER_DIR:~-1%"=="\" set "INSTALLER_DIR=%INSTALLER_DIR:~0,-1%"

rem ---------------------------------------------------------------------------
rem  Locate a Python interpreter to run bootstrap.py.
rem  Order: explicit BLENDCAP_PYTHON > deps venv > managed 3.12 > uv python >
rem         py launcher > PATH python.
rem  bootstrap.py itself provisions the full CPython 3.12 via uv if needed.
rem ---------------------------------------------------------------------------
set "BOOTSTRAP_PY="

if defined BLENDCAP_PYTHON (
  if exist "%BLENDCAP_PYTHON%" set "BOOTSTRAP_PY=%BLENDCAP_PYTHON%"
)

if not defined BOOTSTRAP_PY if defined BLENDCAP_DEPS_DIR (
  if exist "%BLENDCAP_DEPS_DIR%\venv\Scripts\python.exe" (
    set "BOOTSTRAP_PY=%BLENDCAP_DEPS_DIR%\venv\Scripts\python.exe"
  )
)

if not defined BOOTSTRAP_PY if exist "%INSTALLER_DIR%\_tools\python\cpython-3.12-windows-x86_64-none\python.exe" (
  set "BOOTSTRAP_PY=%INSTALLER_DIR%\_tools\python\cpython-3.12-windows-x86_64-none\python.exe"
)

if not defined BOOTSTRAP_PY (
  for %%P in ("python.exe" "python3.exe" "py.exe") do (
    where %%P >nul 2>&1
    if !ERRORLEVEL! EQU 0 (
      for /f "delims=" %%I in ('where %%P') do (
        if not defined BOOTSTRAP_PY set "BOOTSTRAP_PY=%%I"
      )
    )
  )
)

if not defined BOOTSTRAP_PY (
  echo [BlendCap] ERROR: no Python found to start the installer.
  echo [BlendCap] Install Python 3.12 from https://www.python.org/downloads/
  echo [BlendCap] and make sure it is on PATH, then run this again.
  goto :end
)

echo [BlendCap] Using Python: %BOOTSTRAP_PY%
echo.

"%BOOTSTRAP_PY%" "%INSTALLER_DIR%\bootstrap.py" %*

:end
echo.
echo ======================================================================
echo   BlendCap installer finished. You can close this window.
echo ======================================================================
pause >nul
endlocal
