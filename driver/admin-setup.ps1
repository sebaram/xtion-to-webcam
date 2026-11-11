# One-time, elevated (like installing a camera driver): registers the Media
# Foundation camera source machine-wide so the Windows frame server can load
# it. Afterwards the tray app creates one camera per Xtion without elevation.
#Requires -RunAsAdministrator
$ErrorActionPreference = 'Stop'
$root = Split-Path -Parent $PSScriptRoot
$dest = Join-Path $env:ProgramFiles 'XtionWebcam'
$logDir = Join-Path $env:ProgramData 'XtionWebcam'
$dll = Join-Path $dest 'XtionMFSource.dll'

New-Item -ItemType Directory -Force $dest, $logDir | Out-Null
# diagnostics log: written by the frame server (LOCAL SERVICE) and by apps
# that load the source in-process (any signed-in user)
icacls $logDir /grant '*S-1-5-19:(OI)(CI)M' '*S-1-5-11:(OI)(CI)M' /T | Out-Null

# retire the elevated relay and the system-wide camera of earlier versions
Get-Process mfvhost, mfvhostX -ErrorAction SilentlyContinue | Stop-Process -Force
Push-Location $root
try {
    & "$root\.venv\Scripts\python.exe" -c "from xtion_webcam.mfcam import remove_system_camera as r; r('Xtion Virtual Camera'); r('Xtion')"
} finally { Pop-Location }

# the frame server may still have the old DLL loaded: rename it (allowed), then copy
Get-ChildItem $dest -Filter '*.old' | Remove-Item -ErrorAction SilentlyContinue
if (Test-Path $dll) { Rename-Item $dll ("XtionMFSource.{0}.old" -f (Get-Date -Format yyyyMMddHHmmss)) }
Copy-Item "$root\driver\bin\x64\XtionMFSource.dll" $dll

$p = Start-Process regsvr32 -ArgumentList '/s', "`"$dll`"" -Wait -PassThru
if ($p.ExitCode) { throw "regsvr32 failed ($($p.ExitCode))" }
Write-Host "Registered $dll. Now start the tray app (no elevation needed):"
Write-Host "  .\.venv\Scripts\python.exe -m xtion_webcam.tray"
