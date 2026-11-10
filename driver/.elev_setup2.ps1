$ErrorActionPreference = 'Continue'
$d = 'C:\dev\xtion-to-webcam\driver'
$out = Join-Path $d 'setup2_out.txt'
"=== regsvr32 64f (HKLM) ===" | Out-File $out
$rc = Start-Process regsvr32 -ArgumentList '/s', "$d\bin\x64\XtionMFSource64f.dll" -Wait -PassThru
"regsvr32 exit: $($rc.ExitCode)" | Out-File $out -Append
"=== HKLM InprocServer32 ===" | Out-File $out -Append
(Get-ItemProperty 'Registry::HKEY_CLASSES_ROOT\CLSID\{B7A6E91F-4C10-4B9E-8F5E-33C7D1E2F4A6}\InprocServer32').'(default)' | Out-File $out -Append
"=== start relay mfvhostX detached ===" | Out-File $out -Append
$old = Get-Process mfvhost, mfvhostX -ErrorAction SilentlyContinue
if ($old) { Stop-Process -Id $old.Id -Force }
Start-Process "$d\bin\x64\mfvhostX.exe" -ArgumentList 'Xtion Virtual Camera' -WindowStyle Hidden
Start-Sleep 4
Get-Process mfvhostX -ErrorAction SilentlyContinue | Select-Object Id, Path | Out-File $out -Append
