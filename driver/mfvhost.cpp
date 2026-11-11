// Media Foundation virtual camera host for the Xtion.
// Run elevated once; it keeps the virtual camera alive and relays frames from
// Local\XtionVirtualCam (the tray producer, medium IL) to Global\XtionVirtualCam
// so the MF frame server can read them.
//
// Usage: mfvhost.exe [friendlyName]   (Ctrl+C removes the camera and exits)

#define WIN32_LEAN_AND_MEAN
#include <windows.h>
#include <strsafe.h>
#include <mfapi.h>
#include <mferror.h>
#include <share.h>
#include <stdio.h>

#pragma comment(lib, "mfplat.lib")
#pragma comment(lib, "ole32.lib")
#pragma comment(lib, "advapi32.lib")
// MFCreateVirtualCamera is newer than this SDK's mfsensorgroup.lib: use GetProcAddress.

#include "mfvirtualcamera.h"   // downloaded SDK 22621 header (um\)

static const GUID CLSID_XtionMFSource =
    {0xb7a6e91f, 0x4c10, 0x4b9e, {0x8f, 0x5e, 0x33, 0xc7, 0xd1, 0xe2, 0xf4, 0xa6}};

static IMFVirtualCamera* g_vcam = nullptr;

static BOOL WINAPI CtrlHandler(DWORD type) {
    if (type == CTRL_C_EVENT || type == CTRL_BREAK_EVENT || type == CTRL_CLOSE_EVENT) {
        if (g_vcam) {
            g_vcam->Remove();
            g_vcam->Release();
            g_vcam = nullptr;
        }
        ExitProcess(0);
    }
    return FALSE;
}

#define FRAME_W 640
#define FRAME_H 480
#define W_MAX 1280
#define H_MAX 1024
#define MAX_BYTES (W_MAX * H_MAX * 4)  // BGRA rows (stride w*4), size from the header
#pragma pack(push, 4)
struct ShmHeader {
    DWORD magic, width, height, fps, seq, pad0, pad1, pad2;
};
#pragma pack(pop)
static const DWORD SHM_MAGIC = 0x31565458;  // "XTV1"

int wmain(int argc, wchar_t** argv) {
    static FILE* vlog = nullptr;
    FILE* vl = _fsopen("C:\\dev\\xtion-to-webcam\\driver\\vcam_host.log", "a", _SH_DENYNO);
    if (!vl) vlog = stderr; else vlog = vl;
    CoInitializeEx(nullptr, COINIT_MULTITHREADED);
    HRESULT hr = MFStartup(MF_VERSION);
    if (FAILED(hr)) { fprintf(vlog, "MFStartup failed 0x%08x", (unsigned)hr); fflush(vlog); return 1; }

    wchar_t friendly[128] = L"Xtion Virtual Camera";
    if (argc > 1) StringCchPrintfW(friendly, 128, L"%s", argv[1]);
    wchar_t sourceId[64];
    StringCchPrintfW(sourceId, 64, L"{%08lX-%04lX-%04lX-%02X%02X-%02X%02X%02X%02X%02X%02X}",
                     CLSID_XtionMFSource.Data1, CLSID_XtionMFSource.Data2, CLSID_XtionMFSource.Data3,
                     CLSID_XtionMFSource.Data4[0], CLSID_XtionMFSource.Data4[1],
                     CLSID_XtionMFSource.Data4[2], CLSID_XtionMFSource.Data4[3],
                     CLSID_XtionMFSource.Data4[4], CLSID_XtionMFSource.Data4[5],
                     CLSID_XtionMFSource.Data4[6], CLSID_XtionMFSource.Data4[7]);

    HANDLE local = OpenFileMappingW(FILE_MAP_READ, FALSE, L"Local\\XtionVirtualCam");
    if (!local) {
        fprintf(vlog, "Local\\XtionVirtualCam not found - start the tray app first, then rerun mfvhost."); fflush(vlog);
        MFShutdown();
        return 1;
    }
    HANDLE localMap = local;
    const BYTE* src = (const BYTE*)MapViewOfFile(local, FILE_MAP_READ, 0, 0, 0);

    SECURITY_ATTRIBUTES sa{};
    SECURITY_DESCRIPTOR sd{};
    InitializeSecurityDescriptor(&sd, SECURITY_DESCRIPTOR_REVISION);
    SetSecurityDescriptorDacl(&sd, TRUE, nullptr, FALSE);   // NULL DACL: frame server can read
    sa.nLength = sizeof(sa);
    sa.lpSecurityDescriptor = &sd;
    sa.bInheritHandle = FALSE;

    HANDLE global = CreateFileMappingW(nullptr, &sa, PAGE_READWRITE, 0,
                                       (DWORD)(32 + MAX_BYTES),
                                       L"Global\\XtionVCam2");  // fresh name: the old
                                       // Global\XtionVirtualCam section has a broken DACL
    if (!global) {
        wprintf(L"Global mapping failed %lu (elevation required)\n", GetLastError());
    }

    typedef HRESULT(WINAPI* PFN_MFCreateVirtualCamera)(
        int type, int lifetime, int access, LPCWSTR friendlyName, LPCWSTR sourceId,
        const GUID* categories, ULONG categoryCount, IMFVirtualCamera** virtualCamera);
    HMODULE mfsensorgroup = LoadLibraryW(L"mfsensorgroup.dll");
    if (!mfsensorgroup) {
        fprintf(vlog, "mfsensorgroup.dll not found"); fflush(vlog);
        CloseHandle(global);
        UnmapViewOfFile(src);
        CloseHandle(local);
        MFShutdown();
        return 1;
    }
    auto fnCreate = (PFN_MFCreateVirtualCamera)(void*)GetProcAddress(mfsensorgroup, "MFCreateVirtualCamera");
    if (!fnCreate) {
        fprintf(vlog, "MFCreateVirtualCamera not exported (needs Windows 11 22000+)"); fflush(vlog);
        FreeLibrary(mfsensorgroup);
        CloseHandle(global);
        UnmapViewOfFile(src);
        CloseHandle(local);
        MFShutdown();
        return 1;
    }

    hr = fnCreate(0,                // MFVirtualCameraType_SoftwareCameraSource
                  1,                // MFVirtualCameraLifetime_System
                  1,                // MFVirtualCameraAccess_AllUsers (required by System)
                  friendly, sourceId, nullptr, 0, &g_vcam);
    if (FAILED(hr)) {
        fprintf(vlog, "MFCreateVirtualCamera failed 0x%08x", (unsigned)hr); fflush(vlog);
        CloseHandle(global);
        UnmapViewOfFile(src);
        CloseHandle(local);
        MFShutdown();
        return 1;
    }
    hr = g_vcam->Start(nullptr);
    fprintf(vlog, "MFCreateVirtualCamera / Start hr=0x%08x (non-fatal: consumers start it)", (unsigned)hr); fflush(vlog);
    wprintf(L"Camera app / Edge should list '%s'. Ctrl+C to stop.\n", friendly);
    const volatile ShmHeader* srchdr = (const volatile ShmHeader*)src;
    // Relay loop: take the Global write view when available (a stale mapping
    // from an old relay can deny it - retry until it's gone), then relay forever.
    ShmHeader* dst = nullptr;
    for (int attempt = 0; !dst && attempt < 60; ++attempt) {
        dst = (ShmHeader*)MapViewOfFile(global, FILE_MAP_WRITE | FILE_MAP_READ, 0, 0, 0);
        if (!dst) {
            fprintf(vlog, "Global write view attempt %d err=%lu", attempt, GetLastError()); fflush(vlog);
            Sleep(5000);
        }
    }
    if (!dst) {
        fprintf(vlog, "giving up on Global view; camera stays registered"); fflush(vlog);
        // keep the camera alive; the relay just idles until this restarts
        Sleep(INFINITE);
    }
    dst->magic = SHM_MAGIC;
    static BYTE localBytes[MAX_BYTES];
    while (true) {
        ShmHeader s1;
        CopyMemory(&s1, (const void*)srchdr, sizeof(ShmHeader));
        if (s1.magic == SHM_MAGIC && (s1.seq & 1) == 0) {
            int w = s1.width > 0 && s1.width <= W_MAX ? (int)s1.width : FRAME_W;
            int h = s1.height > 0 && s1.height <= H_MAX ? (int)s1.height : FRAME_H;
            size_t bytes = (size_t)w * h * 4;
            if (bytes <= MAX_BYTES) CopyMemory(localBytes, (const void*)(srchdr + 1), bytes);
            MemoryBarrier();
            if (((const volatile ShmHeader*)srchdr)->seq != s1.seq) { Sleep(0); continue; }
            // write to Global with our own seqlock (odd while copying, even after)
            DWORD next = s1.seq + 2;
            dst->seq = next;
            if (bytes <= MAX_BYTES) CopyMemory((void*)(dst + 1), localBytes, bytes);
            dst->width = (DWORD)w;
            dst->height = (DWORD)h;
            dst->fps = s1.fps ? s1.fps : 30;
            MemoryBarrier();
            dst->seq = next + 1;
        }
        Sleep(31);
    }

    if (g_vcam) { g_vcam->Remove(); g_vcam->Release(); g_vcam = nullptr; }
    UnmapViewOfFile((const void*)dst);
    CloseHandle(global);
    UnmapViewOfFile(src);
    CloseHandle(local);
    MFShutdown();
    return 0;
}
