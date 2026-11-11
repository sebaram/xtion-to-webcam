@echo off
call "C:\Program Files (x86)\Microsoft Visual Studio\2019\BuildTools\VC\Auxiliary\Build\vcvarsall.bat" x64 >nul || exit /b 1
cd /d C:\dev\xtion-to-webcam\driver\build
cl /nologo /LD /O2 /MT /EHsc /W3 /I..\ ..\XtionMFSource.cpp ..\XtionMFSource.def /link /OUT:..\bin\x64\XtionMFSource64f.dll mfplat.lib mfuuid.lib strmiids.lib ole32.lib
cl /nologo /O2 /MT /EHsc /W3 /I..\ ..\mfvhost.cpp /link /OUT:..\bin\x64\mfvhostX.exe mfplat.lib ole32.lib advapi32.lib
