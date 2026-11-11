# Install from a source checkout. (End users: download XtionCamera-*.zip from
# the GitHub releases and run XtionCamera.exe instead - no Python needed.)
$ErrorActionPreference = 'Stop'
$root = $PSScriptRoot

if (-not (Test-Path "$root\driver\bin\x64\XtionMFSource.dll")) {
    & "$root\driver\build.ps1"
}
python -m venv "$root\.venv"
& "$root\.venv\Scripts\python.exe" -m pip install --disable-pip-version-check -q -U pip
& "$root\.venv\Scripts\python.exe" -m pip install --disable-pip-version-check -q -r "$root\requirements.txt"

# The tray app does the rest on first run: one UAC prompt to register the
# Windows camera, per-user DirectShow cameras, and start with Windows.
Start-Process "$root\.venv\Scripts\pythonw.exe" -ArgumentList "`"$root\XtionCamera.pyw`"" -WorkingDirectory $root
Write-Host 'Xtion Camera is starting in the taskbar notification area.'
