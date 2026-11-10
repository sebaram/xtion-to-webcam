$ErrorActionPreference = 'Stop'
$root = $PSScriptRoot

if (-not (Test-Path "$root\driver\bin\x64\XtionVirtualCam.dll")) {
    & "$root\driver\build.ps1"
}
if (-not (Test-Path 'C:\Program Files\OpenNI2\Redist\OpenNI2.dll') -and
    -not (Test-Path 'C:\Program Files (x86)\OpenNI2\Redist\OpenNI2.dll')) {
    Write-Warning 'OpenNI2 not found. Install OpenNI2 2.2.0.33 x64: https://structure.io/openni'
}

python -m venv "$root\.venv"
& "$root\.venv\Scripts\python.exe" -m pip install --disable-pip-version-check -q -U pip
& "$root\.venv\Scripts\python.exe" -m pip install --disable-pip-version-check -q -r "$root\requirements.txt"
& "$root\.venv\Scripts\python.exe" "$root\driver\register.py"

Write-Host "Ready. Start the taskbar app with: .\.venv\Scripts\python.exe -m xtion_webcam.tray"
