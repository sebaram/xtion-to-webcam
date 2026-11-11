# One-time install: Python env, camera registration (one UAC prompt for the
# Windows/Media Foundation camera), start at sign-in, and launch the tray app.
$ErrorActionPreference = 'Stop'
$root = $PSScriptRoot

if (-not (Test-Path "$root\driver\bin\x64\XtionMFSource.dll")) {
    & "$root\driver\build.ps1"
}
if (-not (Test-Path 'C:\Program Files\OpenNI2\Redist\OpenNI2.dll') -and
    -not (Test-Path 'C:\Program Files (x86)\OpenNI2\Redist\OpenNI2.dll')) {
    Write-Warning 'OpenNI2 not found. Install OpenNI2 2.2.0.33 x64: https://structure.io/openni'
}

python -m venv "$root\.venv"
& "$root\.venv\Scripts\python.exe" -m pip install --disable-pip-version-check -q -U pip
& "$root\.venv\Scripts\python.exe" -m pip install --disable-pip-version-check -q -r "$root\requirements.txt"
& "$root\.venv\Scripts\python.exe" "$root\driver\register.py"   # DirectShow, per user

Write-Host 'Registering the Windows camera source (approve the administrator prompt)...'
$p = Start-Process powershell -Verb RunAs -Wait -PassThru -ArgumentList '-NoProfile', '-ExecutionPolicy', 'Bypass', '-File', "`"$root\driver\admin-setup.ps1`""
if ($p.ExitCode) { Write-Warning 'Windows camera registration failed; DirectShow apps (Zoom, OBS) still work.' }

$lnk = Join-Path ([Environment]::GetFolderPath('Startup')) 'Xtion Camera.lnk'
$s = (New-Object -ComObject WScript.Shell).CreateShortcut($lnk)
$s.TargetPath = "$root\.venv\Scripts\pythonw.exe"
$s.Arguments = '-m xtion_webcam.tray'
$s.WorkingDirectory = $root
$s.Save()
Start-Process "$root\.venv\Scripts\pythonw.exe" -ArgumentList '-m', 'xtion_webcam.tray' -WorkingDirectory $root
Write-Host 'Ready: the tray app is running and starts at sign-in. Pick "Xtion Camera" in any app.'
