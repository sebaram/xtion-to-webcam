# Run this elevated once: registers the MF virtual camera source and starts the
# vcam host (which relays Local\ frames to Global\ for the frame server).
# All output goes to $env:TEMP\xtion_mf_setup.log for diagnosis.
$ErrorActionPreference = 'Continue'
$here = Split-Path -Parent $MyInvocation.MyCommand.Path
$log = Join-Path $env:TEMP 'xtion_mf_setup.log'
Start-Transcript -Path ($log + '.1') -Force | Out-Null
Write-Host "=== elevated setup starting ==="

regsvr32 /s "$here\bin\x64\XtionMFSource64e.dll"
Write-Host "regsvr32 exit: $LASTEXITCODE"

Write-Host "starting mfvhost (Local->Global relay + MFCreateVirtualCamera)..."
& "$here\bin\x64\mfvhost.exe" "Xtion Virtual Camera" *>> $log
Write-Host "mfvhost exited: $LASTEXITCODE"
Stop-Transcript | Out-Null
