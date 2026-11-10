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

$bat = @"
@echo off
call "$vcvarsall" x64 >nul || exit /b 1
cd /d "$root\driver\build" || exit /b 1
cl /nologo /LD /O2 /MT /EHsc /W3 "$root\driver\XtionVirtualCam.cpp" "$root\driver\XtionVirtualCam.def" /link /OUT:"$root\driver\bin\x64\XtionVC640.dll" ole32.lib oleaut32.lib uuid.lib strmiids.lib quartz.lib user32.lib winmm.lib || exit /b 1
cl /nologo /LD /O2 /MT /EHsc /W3 /I"$root\driver" "$root\driver\XtionMFSource.cpp" "$root\driver\XtionMFSource.def" /link /OUT:"$root\driver\bin\x64\XtionMFSource64f.dll" mfplat.lib mfuuid.lib strmiids.lib ole32.lib || exit /b 1
cl /nologo /O2 /MT /EHsc /W3 /I"$root\driver" "$root\driver\mfvhost.cpp" /link /OUT:"$root\driver\bin\x64\mfvhostX.exe" mfplat.lib ole32.lib advapi32.lib || exit /b 1
call "$vcvarsall" x86 >nul || exit /b 1
cl /nologo /LD /O2 /MT /EHsc /W3 "$root\driver\XtionVirtualCam.cpp" "$root\driver\XtionVirtualCam.def" /link /OUT:"$root\driver\bin\x86\XtionVC32.dll" ole32.lib oleaut32.lib uuid.lib strmiids.lib quartz.lib user32.lib winmm.lib
"@
$script = Join-Path $env:TEMP 'build_xtion_vcam.bat'
Set-Content -Path $script -Value $bat -Encoding ascii
cmd /c $script
if ($LASTEXITCODE -ne 0) { throw "Build failed ($LASTEXITCODE)." }
Get-Item "$root\driver\bin\x64\XtionVC640.dll", "$root\driver\bin\x64\XtionMFSource64f.dll", "$root\driver\bin\x64\mfvhostX.exe", "$root\driver\bin\x86\XtionVC32.dll" |
    Select-Object FullName, Length
