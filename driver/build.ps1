$ErrorActionPreference = 'Stop'
$patterns = @(
    'C:\Program Files (x86)\Microsoft Visual Studio\2019\*\VC\Auxiliary\Build\vcvarsall.bat',
    'C:\Program Files\Microsoft Visual Studio\2022\*\VC\Auxiliary\Build\vcvarsall.bat',
    'C:\Program Files\Microsoft Visual Studio\18\*\VC\Auxiliary\Build\vcvarsall.bat'
)
$vcvarsall = Get-ChildItem $patterns -ErrorAction SilentlyContinue |
    Select-Object -First 1 -ExpandProperty FullName
if (-not $vcvarsall) { throw 'MSVC x64 build tools not found (VS 2019/2022 with C++ workload).' }

$root = Split-Path -Parent $PSScriptRoot
New-Item -ItemType Directory -Force "$root\driver\build", "$root\driver\bin\x64", "$root\driver\bin\x86" | Out-Null
$outputs = "$root\driver\bin\x64\XtionVC640.dll", "$root\driver\bin\x64\XtionMFSource.dll", "$root\driver\bin\x86\XtionVC32.dll"
# Apps using the camera keep these DLLs loaded: a loaded DLL can be renamed, not overwritten.
Get-ChildItem "$root\driver\bin" -Recurse -Filter '*.old' | Remove-Item -ErrorAction SilentlyContinue
foreach ($o in $outputs) { if (Test-Path $o) { Move-Item -Force $o "$o.$(Get-Random).old" } }

$bat = @"
@echo off
call "$vcvarsall" x64 >nul || exit /b 1
cd /d "$root\driver\build" || exit /b 1
cl /nologo /LD /O2 /MT /EHsc /W3 "$root\driver\XtionVirtualCam.cpp" "$root\driver\XtionVirtualCam.def" /link /OUT:"$root\driver\bin\x64\XtionVC640.dll" ole32.lib oleaut32.lib uuid.lib strmiids.lib quartz.lib user32.lib winmm.lib || exit /b 1
cl /nologo /LD /O2 /MT /EHsc /W3 "$root\driver\XtionMFSource.cpp" "$root\driver\XtionMFSource.def" /link /OUT:"$root\driver\bin\x64\XtionMFSource.dll" mfplat.lib mfuuid.lib strmiids.lib ole32.lib advapi32.lib || exit /b 1
call "$vcvarsall" x86 >nul || exit /b 1
cl /nologo /LD /O2 /MT /EHsc /W3 "$root\driver\XtionVirtualCam.cpp" "$root\driver\XtionVirtualCam.def" /link /OUT:"$root\driver\bin\x86\XtionVC32.dll" ole32.lib oleaut32.lib uuid.lib strmiids.lib quartz.lib user32.lib winmm.lib
"@
$script = Join-Path $env:TEMP 'build_xtion_vcam.bat'
Set-Content -Path $script -Value $bat -Encoding ascii
cmd /c $script
if ($LASTEXITCODE -ne 0) { throw "Build failed ($LASTEXITCODE)." }
Get-Item $outputs | Select-Object FullName, Length
