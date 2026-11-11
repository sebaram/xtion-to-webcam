# Build dist\XtionCamera-<version>.zip: a standalone XtionCamera.exe (no Python
# needed) with the camera DLLs bundled. Usage: .\release.ps1 0.3.0
param([Parameter(Mandatory)][string]$Version)
$ErrorActionPreference = 'Stop'
$root = $PSScriptRoot
$py = "$root\.venv\Scripts\python.exe"
Set-Location $root

& $py -m pip install --disable-pip-version-check -q pyinstaller   # build-time only
Remove-Item -Recurse -Force "$root\build\XtionCamera", "$root\dist\XtionCamera" -ErrorAction SilentlyContinue
& $py -m PyInstaller --noconfirm --clean --windowed --name XtionCamera `
    --icon "$root\xtion_webcam\icon.ico" `
    --add-data "$root\xtion_webcam\icon.ico;." `
    --add-binary "$root\driver\bin\x64\XtionMFSource.dll;." `
    --add-binary "$root\driver\bin\x64\XtionVC640.dll;." `
    --add-binary "$root\driver\bin\x86\XtionVC32.dll;." `
    --exclude-module cv2 --exclude-module PIL `
    "$root\XtionCamera.pyw"
if ($LASTEXITCODE) { throw "PyInstaller failed ($LASTEXITCODE)" }

Copy-Item "$root\README.md" "$root\dist\XtionCamera\README.md"
$zip = "$root\dist\XtionCamera-$Version.zip"
Remove-Item $zip -ErrorAction SilentlyContinue
Compress-Archive -Path "$root\dist\XtionCamera" -DestinationPath $zip
Get-Item $zip | Select-Object FullName, Length
