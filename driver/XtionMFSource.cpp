// Xtion Media Foundation virtual camera source (Media Foundation "software camera").
// Reads top-down RGB frames from the shared mapping Global\XtionVirtualCam (or
// Local\XtionVirtualCam) published by xtion_webcam.vcam.
//
// Register elevated: regsvr32 XtionMFSource64.dll
// The class factory is queried for the sourceId CLSID by MFCreateVirtualCamera.

#define WIN32_LEAN_AND_MEAN
#include <windows.h>
#include <strsafe.h>
#include <mfapi.h>
#include <mfidl.h>
#include <mferror.h>
#include <propvarutil.h>
#include <ks.h>
#include <ksproxy.h>
#include <ksmedia.h>
#include <uuids.h>
#include <stdio.h>
#include <share.h>
#include <stdarg.h>
#include <sddl.h>
#include <new>

#pragma comment(lib, "mfplat.lib")
#pragma comment(lib, "mfuuid.lib")
#pragma comment(lib, "strmiids.lib")
#pragma comment(lib, "ole32.lib")
#pragma comment(lib, "advapi32.lib")

// #pragma region Application or Games Family — IMFSampleAllocatorControl is
// already declared by mfidl.h (DA62B958-3A38-4A97-BD27-149C640C0771).

#ifndef MF_VIRTUALCAMERA_PROVIDE_ASSOCIATED_CAMERA_SOURCES
// {f0273718-4a4d-4ac5-a15d-305eb5e90667} — not in the 19041 SDK headers
static const GUID MF_VIRTUALCAMERA_PROVIDE_ASSOCIATED_CAMERA_SOURCES =
    {0xf0273718, 0x4a4d, 0x4ac5, {0xa1, 0x5d, 0x30, 0x5e, 0xb5, 0xe9, 0x06, 0x67}};
#endif

// {B7A6E91F-4C10-4B9E-8F5E-33C7D1E2F4A6}; camera N uses last byte 0xA6 + N.
static const GUID CLSID_XtionMFSource =
    {0xb7a6e91f, 0x4c10, 0x4b9e, {0x8f, 0x5e, 0x33, 0xc7, 0xd1, 0xe2, 0xf4, 0xa6}};
static const int MAX_CAMS = 4;
static GUID CamClsid(int index) {
    GUID g = CLSID_XtionMFSource;
    g.Data4[7] = (BYTE)(g.Data4[7] + index);
    return g;
}
static int CamIndex(REFCLSID c) {
    for (int i = 0; i < MAX_CAMS; ++i)
        if (c == CamClsid(i)) return i;
    return -1;
}

static HMODULE g_hmodule = nullptr;
static LONG g_objects = 0;
static FILE* g_log = nullptr;
static CRITICAL_SECTION g_logcs;

static void Log(const char* fmt, ...) {
    if (!g_log) return;
    EnterCriticalSection(&g_logcs);
    va_list ap;
    va_start(ap, fmt);
    fprintf(g_log, "[%lu][%lu][%llu] ", GetCurrentProcessId(), GetCurrentThreadId(),
            (unsigned long long)(GetTickCount64() % (24ULL * 3600 * 1000)));
    vfprintf(g_log, fmt, ap);
    fprintf(g_log, "\n");
    fflush(g_log);
    va_end(ap);
    LeaveCriticalSection(&g_logcs);
}

// the mapping header carries the real size; these are only allocation bounds
#define W_MAX 1280
#define H_MAX 1024
#define MAX_BYTES (W_MAX * H_MAX * 4)

#pragma pack(push, 4)
struct ShmHeader {
    DWORD magic, width, height, fps, seq, pad0, pad1, pad2;
};
#pragma pack(pop)

static const DWORD SHM_MAGIC = 0x31565458;  // "XTV1"

// Frames for camera N. The frame server hosts this source as LOCAL SERVICE in
// session 0, which cannot see the producer's Local\ section, so the source
// creates Global\XtionCamN (services hold SeCreateGlobalPrivilege) and the
// non-elevated producer opens it and mirrors frames into it. A source loaded
// in a user process (e.g. MFCreateVirtualCamera's validation) reads Local\.
struct FrameShm {
    int index = 0;
    HANDLE map = nullptr;
    const volatile ShmHeader* hdr = nullptr;
    ULONGLONG nextTry = 0;

    bool Open() {
        if (hdr) return true;
        ULONGLONG now = GetTickCount64();
        if (now < nextTry) return false;
        nextTry = now + 1000;
        char name[64];
        StringCchPrintfA(name, 64, "Global\\XtionCam%d", index);
        if (TryCreateGlobal(name)) { Log("shm: %s created/attached", name); return true; }
        if (index == 0) StringCchCopyA(name, 64, "Local\\XtionVirtualCam");
        else StringCchPrintfA(name, 64, "Local\\XtionVirtualCam%d", index);
        if (TryOpen(name)) { Log("shm: %s attached", name); return true; }
        return false;
    }
    void Close() {
        if (hdr) { UnmapViewOfFile((const void*)hdr); hdr = nullptr; }
        if (map) { CloseHandle(map); map = nullptr; }
    }
    // Producer size from the header; false when no producer has written yet.
    bool ReadSize(int* pw, int* ph, int* pfps) {
        if (!Open() || hdr->magic != SHM_MAGIC) return false;
        int lw = (int)hdr->width, lh = (int)hdr->height, lf = (int)hdr->fps;
        if (lw <= 0 || lw > W_MAX || lh <= 0 || lh > H_MAX) return false;
        *pw = lw; *ph = lh; *pfps = lf ? lf : 30;
        return true;
    }
    // Copies the producer's top-down BGRA frame into dst (dw x dh, stride dw*4,
    // top-down: MF_MT_DEFAULT_STRIDE is positive). A producer size different
    // from the negotiated one is nearest-neighbour scaled; no producer -> black.
    void CopyTo(BYTE* dst, int dw, int dh) {
        if (Open() && hdr->magic == SHM_MAGIC) {
            const BYTE* src = (const BYTE*)(hdr + 1);
            for (int attempt = 0; attempt < 4; ++attempt) {
                DWORD s1 = hdr->seq;
                MemoryBarrier();
                if (s1 & 1) { Sleep(1); continue; }
                int sw = (int)hdr->width, sh = (int)hdr->height;
                if (sw <= 0 || sw > W_MAX || sh <= 0 || sh > H_MAX) break;
                if (sw == dw && sh == dh) {
                    CopyMemory(dst, src, (size_t)dw * dh * 4);
                } else {
                    for (int y = 0; y < dh; ++y) {
                        const DWORD* srow = (const DWORD*)(src + (size_t)(y * sh / dh) * sw * 4);
                        DWORD* drow = (DWORD*)(dst + (size_t)y * dw * 4);
                        for (int x = 0; x < dw; ++x) drow[x] = srow[x * sw / dw];
                    }
                }
                MemoryBarrier();
                if (hdr->seq == s1) return;
            }
            return;  // shortcut: a frame torn by 4 straight rewrites is shown as-is
        }
        ZeroMemory(dst, (size_t)dw * dh * 4);
    }
  private:
    bool TryCreateGlobal(const char* name) {
        // Everyone may read/write: the producer runs as the (non-admin) user.
        PSECURITY_DESCRIPTOR sd = nullptr;
        if (!ConvertStringSecurityDescriptorToSecurityDescriptorA("D:(A;;GA;;;WD)", SDDL_REVISION_1, &sd, nullptr))
            return false;
        SECURITY_ATTRIBUTES sa = {sizeof(sa), sd, FALSE};
        HANDLE h = CreateFileMappingA(INVALID_HANDLE_VALUE, &sa, PAGE_READWRITE, 0,
                                      (DWORD)(sizeof(ShmHeader) + MAX_BYTES), name);
        LocalFree(sd);
        return h && Map(h);
    }
    bool TryOpen(const char* name) {
        HANDLE h = OpenFileMappingA(FILE_MAP_READ, FALSE, name);
        return h && Map(h);
    }
    bool Map(HANDLE h) {
        const void* v = MapViewOfFile(h, FILE_MAP_READ, 0, 0, 0);
        if (!v) { CloseHandle(h); return false; }
        map = h; hdr = (const volatile ShmHeader*)v;
        return true;
    }
};

// ------------------------------------------------------ attributes forwarding
#define ATTR_FORWARDS                                                                  \
    IFACEMETHODIMP GetItem(REFGUID guidKey, PROPVARIANT* pValue) override {             \
        return m_store->GetItem(guidKey, pValue); }                                    \
    IFACEMETHODIMP GetItemType(REFGUID guidKey, MF_ATTRIBUTE_TYPE* pType) override {    \
        return m_store->GetItemType(guidKey, pType); }                                 \
    IFACEMETHODIMP CompareItem(REFGUID guidKey, const PROPVARIANT& Value, BOOL* pbResult) override { \
        return m_store->CompareItem(guidKey, Value, pbResult); }                       \
    IFACEMETHODIMP Compare(IMFAttributes* pTheirs, MF_ATTRIBUTES_MATCH_TYPE MatchType, /* NOLINT */ \
                           BOOL* pbResult) override {                                   \
        return m_store->Compare(pTheirs, MatchType, pbResult); }                       \
    IFACEMETHODIMP GetUINT32(REFGUID guidKey, UINT32* punValue) override {              \
        return m_store->GetUINT32(guidKey, punValue); }                                \
    IFACEMETHODIMP GetUINT64(REFGUID guidKey, UINT64* punValue) override {              \
        return m_store->GetUINT64(guidKey, punValue); }                                \
    IFACEMETHODIMP GetDouble(REFGUID guidKey, double* pfValue) override {               \
        return m_store->GetDouble(guidKey, pfValue); }                                 \
    IFACEMETHODIMP GetGUID(REFGUID guidKey, GUID* pguidValue) override {                \
        return m_store->GetGUID(guidKey, pguidValue); }                                \
    IFACEMETHODIMP GetStringLength(REFGUID guidKey, UINT32* pcchLength) override {      \
        return m_store->GetStringLength(guidKey, pcchLength); }                        \
    IFACEMETHODIMP GetString(REFGUID guidKey, PWSTR pwszValue, UINT32 cchBufSize, UINT32* pcchLength) override { \
        return m_store->GetString(guidKey, pwszValue, cchBufSize, pcchLength); }       \
    IFACEMETHODIMP GetAllocatedString(REFGUID guidKey, LPWSTR* ppwszValue, UINT32* pcchLength) override { \
        return m_store->GetAllocatedString(guidKey, ppwszValue, pcchLength); }         \
    IFACEMETHODIMP GetBlobSize(REFGUID guidKey, UINT32* pcbBlobSize) override {         \
        return m_store->GetBlobSize(guidKey, pcbBlobSize); }                           \
    IFACEMETHODIMP GetBlob(REFGUID guidKey, BYTE* pBuf, UINT32 cbBufSize, UINT32* pcbBlobSize) override { \
        return m_store->GetBlob(guidKey, pBuf, cbBufSize, pcbBlobSize); }              \
    IFACEMETHODIMP GetAllocatedBlob(REFGUID guidKey, BYTE** ppBuf, UINT32* pcbSize) override { \
        return m_store->GetAllocatedBlob(guidKey, ppBuf, pcbSize); }                   \
    IFACEMETHODIMP GetUnknown(REFGUID guidKey, REFIID riid, void** ppv) override {      \
        return m_store->GetUnknown(guidKey, riid, ppv); }                              \
    IFACEMETHODIMP SetItem(REFGUID guidKey, const PROPVARIANT& Value) override {        \
        return m_store->SetItem(guidKey, Value); }                                     \
    IFACEMETHODIMP DeleteItem(REFGUID guidKey) override                                 \
        { return m_store->DeleteItem(guidKey); }                                       \
    IFACEMETHODIMP DeleteAllItems() override { return m_store->DeleteAllItems(); }      \
    IFACEMETHODIMP SetUINT32(REFGUID guidKey, UINT32 unValue) override {                \
        return m_store->SetUINT32(guidKey, unValue); }                                 \
    IFACEMETHODIMP SetUINT64(REFGUID guidKey, UINT64 unValue) override {                \
        return m_store->SetUINT64(guidKey, unValue); }                                 \
    IFACEMETHODIMP SetDouble(REFGUID guidKey, double fValue) override {                 \
        return m_store->SetDouble(guidKey, fValue); }                                  \
    IFACEMETHODIMP SetGUID(REFGUID guidKey, const GUID& pguidValue) override {          \
        return m_store->SetGUID(guidKey, pguidValue); }                                \
    IFACEMETHODIMP SetString(REFGUID guidKey, const WCHAR* pwszValue) override {        \
        return m_store->SetString(guidKey, pwszValue); }                               \
    IFACEMETHODIMP SetBlob(REFGUID guidKey, const BYTE* pBuf, UINT32 cbBufSize) override { \
        return m_store->SetBlob(guidKey, pBuf, cbBufSize); }                           \
    IFACEMETHODIMP SetUnknown(REFGUID guidKey, IUnknown* pUnknown) override {           \
        return m_store->SetUnknown(guidKey, pUnknown); }                               \
    IFACEMETHODIMP LockStore() override { return m_store->LockStore(); }                \
    IFACEMETHODIMP UnlockStore() override { return m_store->UnlockStore(); }            \
    IFACEMETHODIMP GetCount(UINT32* pcItems) override { return m_store->GetCount(pcItems); } \
    IFACEMETHODIMP GetItemByIndex(UINT32 unIndex, GUID* pguidKey, PROPVARIANT* pValue) override { \
        return m_store->GetItemByIndex(unIndex, pguidKey, pValue); }                   \
    IFACEMETHODIMP CopyAllItems(IMFAttributes* pDest) override                          \
        { return m_store->CopyAllItems(pDest); }

#define ATTR_QI                                                                        \
    if (riid == __uuidof(IMFAttributes)) {                                             \
        *ppv = static_cast<IMFAttributes*>(this);                                      \
        AddRef();                                                                      \
        return S_OK;                                                                   \
    }

#define EVENT_FWD                                                                      \
    IFACEMETHODIMP BeginGetEvent(IMFAsyncCallback* pCallback, IUnknown* punkState) override { \
        EnterCriticalSection(&m_cs);                                                   \
        IMFMediaEventQueue* q = m_queue;                                               \
        LeaveCriticalSection(&m_cs);                                                   \
        if (!q) return MF_E_SHUTDOWN;                                                  \
        return q->BeginGetEvent(pCallback, punkState);                                 \
    }                                                                                  \
    IFACEMETHODIMP EndGetEvent(IMFAsyncResult* pResult, IMFMediaEvent** ppEvent) override { \
        if (!ppEvent) return E_POINTER;                                                \
        EnterCriticalSection(&m_cs);                                                   \
        IMFMediaEventQueue* q = m_queue;                                               \
        LeaveCriticalSection(&m_cs);                                                   \
        if (!q) return MF_E_SHUTDOWN;                                                  \
        return q->EndGetEvent(pResult, ppEvent);                                       \
    }                                                                                  \
    IFACEMETHODIMP GetEvent(DWORD dwFlags, IMFMediaEvent** ppEvent) override {          \
        if (!ppEvent) return E_POINTER;                                                \
        EnterCriticalSection(&m_cs);                                                   \
        IMFMediaEventQueue* q = m_queue;                                               \
        LeaveCriticalSection(&m_cs);                                                   \
        if (!q) return MF_E_SHUTDOWN;                                                  \
        return q->GetEvent(dwFlags, ppEvent);                                          \
    }                                                                                  \
    IFACEMETHODIMP QueueEvent(MediaEventType met, REFGUID guidExtendedType, HRESULT hrStatus, \
                              const PROPVARIANT* pvValue) override {                   \
        EnterCriticalSection(&m_cs);                                                   \
        IMFMediaEventQueue* q = m_queue;                                               \
        LeaveCriticalSection(&m_cs);                                                   \
        if (!q) return MF_E_SHUTDOWN;                                                  \
        return q->QueueEventParamVar(met, guidExtendedType, hrStatus, pvValue);        \
    }


// ------------------------------------------------------------- media stream
struct XtionStream : IMFMediaStream2, IKsControl, IMFAttributes {
  public:
    LONG m_ref = 1;
    IMFAttributes* m_store = nullptr;
    IMFMediaSource* m_source = nullptr;
    IMFStreamDescriptor* m_desc = nullptr;
    IMFMediaEventQueue* m_queue = nullptr;
    IMFVideoSampleAllocatorEx* m_allocator = nullptr;
    FrameShm m_shm;
    MF_STREAM_STATE m_state = MF_STREAM_STATE_STOPPED;
    CRITICAL_SECTION m_cs;
    LONGLONG m_lastSampleTime = -1;
    int m_w = 640, m_h = 480, m_fps = 30;

    XtionStream(IMFMediaSource* source, int index) : m_source(source) {
        m_shm.index = index;
        Log("stream created (camera %d)", index);
        g_objects++;
        m_source->AddRef();
        InitializeCriticalSection(&m_cs);
        HRESULT hr = MFCreateAttributes(&m_store, 12);
        if (SUCCEEDED(hr)) {
            m_store->SetGUID(MF_DEVICESTREAM_STREAM_CATEGORY, PINNAME_VIDEO_CAPTURE);
            m_store->SetUINT32(MF_DEVICESTREAM_STREAM_ID, 0);
            m_store->SetUINT32(MF_DEVICESTREAM_FRAMESERVER_SHARED, 1);
            m_store->SetUINT32(MF_DEVICESTREAM_ATTRIBUTE_FRAMESOURCE_TYPES, MFFrameSourceTypes_Color);
        }
        if (SUCCEEDED(hr)) hr = InitDescriptor();
        if (SUCCEEDED(hr)) hr = MFCreateEventQueue(&m_queue);
        Log("stream init hr=0x%08x", hr);
    }
    ~XtionStream() {
        if (m_queue) { m_queue->Shutdown(); m_queue->Release(); }
        if (m_desc) m_desc->Release();
        if (m_allocator) m_allocator->Release();
        if (m_store) m_store->Release();
        if (m_source) m_source->Release();
        DeleteCriticalSection(&m_cs);
        Log("stream destroyed");
        g_objects--;
    }

    HRESULT InitDescriptor() {
        // pick the producer's current size (falls back to 640x480)
        m_shm.ReadSize(&m_w, &m_h, &m_fps);
        IMFMediaType* type = nullptr;
        HRESULT hr = MFCreateMediaType(&type);
        if (SUCCEEDED(hr)) hr = type->SetGUID(MF_MT_MAJOR_TYPE, MFMediaType_Video);
        if (SUCCEEDED(hr)) hr = type->SetGUID(MF_MT_SUBTYPE, MFVideoFormat_RGB32);
        if (SUCCEEDED(hr)) hr = MFSetAttributeSize(type, MF_MT_FRAME_SIZE, m_w, m_h);
        if (SUCCEEDED(hr)) hr = type->SetUINT32(MF_MT_DEFAULT_STRIDE, m_w * 4);
        if (SUCCEEDED(hr)) hr = type->SetUINT32(MF_MT_INTERLACE_MODE, MFVideoInterlace_Progressive);
        if (SUCCEEDED(hr)) hr = type->SetUINT32(MF_MT_ALL_SAMPLES_INDEPENDENT, TRUE);
        if (SUCCEEDED(hr)) hr = MFSetAttributeRatio(type, MF_MT_FRAME_RATE, m_fps, 1);
        if (SUCCEEDED(hr)) hr = type->SetUINT32(MF_MT_AVG_BITRATE, m_w * m_h * 4 * 8 * m_fps);
        if (SUCCEEDED(hr)) hr = MFSetAttributeRatio(type, MF_MT_PIXEL_ASPECT_RATIO, 1, 1);
        Log("stream descriptor %dx%d@%d hr=0x%08x", m_w, m_h, m_fps, (unsigned)hr);
        if (SUCCEEDED(hr)) hr = MFCreateStreamDescriptor(0, 1, &type, &m_desc);
        if (SUCCEEDED(hr)) {
            IMFMediaTypeHandler* handler = nullptr;
            hr = m_desc->GetMediaTypeHandler(&handler);
            if (SUCCEEDED(hr)) { hr = handler->SetCurrentMediaType(type); handler->Release(); }
        }
        if (type) type->Release();
        return hr;
    }

    IFACEMETHODIMP QueryInterface(REFIID riid, void** ppv) {
        if (!ppv) return E_POINTER;
        *ppv = nullptr;
        if (riid == __uuidof(IUnknown)) {
            *ppv = static_cast<IUnknown*>(static_cast<IMFMediaEventGenerator*>(this));
        } else if (riid == __uuidof(IMFMediaEventGenerator)) {
            *ppv = static_cast<IMFMediaEventGenerator*>(this);
        } else if (riid == __uuidof(IMFMediaStream)) {
            *ppv = static_cast<IMFMediaStream*>(this);
        } else if (riid == __uuidof(IMFMediaStream2)) {
            *ppv = static_cast<IMFMediaStream2*>(this);
        } else if (riid == __uuidof(IKsControl)) {
            *ppv = static_cast<IKsControl*>(this);
        } else if (riid == __uuidof(IMFAttributes)) {
            *ppv = static_cast<IMFAttributes*>(this);
        } else {
            return E_NOINTERFACE;
        }
        AddRef();
        return S_OK;
    }
    IFACEMETHODIMP_(ULONG) AddRef() { return InterlockedIncrement(&m_ref); }
    IFACEMETHODIMP_(ULONG) Release() {
        LONG r = InterlockedDecrement(&m_ref);
        if (r == 0) delete this;
        return r;
    }

    ATTR_FORWARDS
    EVENT_FWD

    IFACEMETHODIMP GetMediaSource(IMFMediaSource** ppMediaSource) override {
        if (!ppMediaSource) return E_POINTER;
        *ppMediaSource = m_source;
        if (m_source) m_source->AddRef();
        return m_source ? S_OK : E_FAIL;
    }
    IFACEMETHODIMP GetStreamDescriptor(IMFStreamDescriptor** ppStreamDescriptor) override {
        if (!ppStreamDescriptor || !m_desc) return E_POINTER;
        *ppStreamDescriptor = m_desc;
        m_desc->AddRef();
        return S_OK;
    }
    IFACEMETHODIMP RequestSample(IUnknown* pToken) override;
    IFACEMETHODIMP SetStreamState(MF_STREAM_STATE value) override { m_state = value; return S_OK; }
    IFACEMETHODIMP GetStreamState(MF_STREAM_STATE* value) override {
        if (!value) return E_POINTER;
        *value = m_state;
        return S_OK;
    }


    // IKsControl (required by the frame server camera-control channel)
    HRESULT WINAPI KsProperty(PKSPROPERTY Property, ULONG PropertyLength,
                              LPVOID PropertyData, ULONG DataLength, ULONG* BytesReturned) {
        (void)Property; (void)PropertyLength; (void)PropertyData; (void)DataLength;
        if (BytesReturned) *BytesReturned = 0;
        return HRESULT_FROM_WIN32(ERROR_SET_NOT_FOUND);
    }
    HRESULT WINAPI KsMethod(PKSMETHOD Method, ULONG MethodLength,
                            LPVOID MethodData, ULONG DataLength, ULONG* BytesReturned) {
        (void)Method; (void)MethodLength; (void)MethodData; (void)DataLength;
        if (BytesReturned) *BytesReturned = 0;
        return HRESULT_FROM_WIN32(ERROR_SET_NOT_FOUND);
    }
    HRESULT WINAPI KsEvent(PKSEVENT Event, ULONG EventLength,
                           LPVOID EventData, ULONG DataLength, ULONG* BytesReturned) {
        (void)Event; (void)EventLength; (void)EventData; (void)DataLength;
        if (BytesReturned) *BytesReturned = 0;
        return HRESULT_FROM_WIN32(ERROR_SET_NOT_FOUND);
    }
    HRESULT OnStart(IMFMediaType* type) {
        EnterCriticalSection(&m_cs);
        if (m_allocator && type) {
            HRESULT ahr = m_allocator->InitializeSampleAllocator(6, type);
            Log("allocator init hr=0x%08x", (unsigned)ahr);
            if (FAILED(ahr)) { m_allocator->Release(); m_allocator = nullptr; }
        }
        m_state = MF_STREAM_STATE_RUNNING;
        HRESULT hr = m_queue->QueueEventParamVar(MEStreamStarted, GUID_NULL, S_OK, nullptr);
        LeaveCriticalSection(&m_cs);
        Log("stream started");
        return hr;
    }
    HRESULT OnStop() {
        m_state = MF_STREAM_STATE_STOPPED;
        Log("stream stopped");
        return m_queue->QueueEventParamVar(MEStreamStopped, GUID_NULL, S_OK, nullptr);
    }
};

IFACEMETHODIMP XtionStream::RequestSample(IUnknown* pToken) {
    // pace to the negotiated frame rate
    const LONGLONG duration = 10000000LL / (m_fps > 0 ? m_fps : 30);
    if (m_lastSampleTime < 0) m_lastSampleTime = MFGetSystemTime();
    LONGLONG target = m_lastSampleTime + duration;
    LONGLONG now = MFGetSystemTime();
    if (now < target) {
        DWORD waitMs = (DWORD)((target - now) / 10000);
        if (waitMs > 100) waitMs = 100;
        Sleep(waitMs);
    }
    now = MFGetSystemTime();
    m_lastSampleTime = now;

    // Samples come from the frame server's allocator when it provides one
    // (cross-process delivery), else plain memory (in-process consumers).
    const DWORD bytes = (DWORD)m_w * m_h * 4;
    IMFSample* sample = nullptr;
    IMFMediaBuffer* buffer = nullptr;
    HRESULT hr;
    if (m_allocator) {
        hr = m_allocator->AllocateSample(&sample);
        if (SUCCEEDED(hr)) hr = sample->GetBufferByIndex(0, &buffer);
    } else {
        hr = MFCreateSample(&sample);
        if (SUCCEEDED(hr)) hr = MFCreateMemoryBuffer(bytes, &buffer);
        if (SUCCEEDED(hr)) hr = sample->AddBuffer(buffer);
    }
    if (SUCCEEDED(hr)) {
        BYTE* dst = nullptr;
        DWORD maxLen = 0, curLen = 0;
        hr = buffer->Lock(&dst, &maxLen, &curLen);
        if (SUCCEEDED(hr)) {
            if (maxLen >= bytes) m_shm.CopyTo(dst, m_w, m_h);
            else hr = MF_E_BUFFERTOOSMALL;
            if (SUCCEEDED(hr)) hr = buffer->SetCurrentLength(bytes);
            buffer->Unlock();
        }
    }
    if (FAILED(hr)) Log("RequestSample hr=0x%08x", (unsigned)hr);
    if (SUCCEEDED(hr)) hr = sample->SetSampleTime(now);
    if (SUCCEEDED(hr)) hr = sample->SetSampleDuration(duration);
    if (SUCCEEDED(hr) && pToken) hr = sample->SetUnknown(MFSampleExtension_Token, pToken);
    if (SUCCEEDED(hr)) hr = m_queue->QueueEventParamUnk(MEMediaSample, GUID_NULL, S_OK, sample);
    if (buffer) buffer->Release();
    if (sample) sample->Release();
    return hr;
}

// ---------------------------------------------------------------- media source
struct XtionSource : IMFMediaSourceEx, IMFGetService, IMFSampleAllocatorControl,
                     IKsControl, IMFAttributes {
  public:
    LONG m_ref = 1;
    IMFAttributes* m_store = nullptr;
    XtionStream* m_stream = nullptr;
    IMFPresentationDescriptor* m_descriptor = nullptr;
    IMFMediaEventQueue* m_queue = nullptr;
    bool m_state_running = false;
    bool m_shutdown = false;
    CRITICAL_SECTION m_cs;

    XtionSource(int index) {
        Log("source created (camera %d)", index);
        g_objects++;
        InitializeCriticalSection(&m_cs);
        MFCreateAttributes(&m_store, 16);

        XtionStream* stream = new XtionStream(this, index);
        m_stream = stream;

        // NOTE: the reference (SimpleMediaSource) sets nothing on the source
        // attributes. PROVIDE_ASSOCIATED / MFT_TRANSFORM made the frame server
        // treat this as a broken wrapping camera and never Start() it.

        // sensor profiles that the camera pipeline looks for
        // (exported by mfplat.dll; not present in this SDK version's .lib)
        typedef HRESULT(WINAPI* PFN_MFCreateSensorProfileCollection)(IMFSensorProfileCollection**);
        typedef HRESULT(WINAPI* PFN_MFCreateSensorProfile)(REFGUID type, UINT32 index, LPCWSTR name, IMFSensorProfile**);
        HMODULE mfplat = GetModuleHandleW(L"mfplat.dll");
        HRESULT hrLocal = S_OK;
        if (mfplat) {
            auto fnCollection = (PFN_MFCreateSensorProfileCollection)(void*)GetProcAddress(mfplat, "MFCreateSensorProfileCollection");
            auto fnProfile = (PFN_MFCreateSensorProfile)(void*)GetProcAddress(mfplat, "MFCreateSensorProfile");
            IMFSensorProfileCollection* collection = nullptr;
            if (fnCollection && SUCCEEDED(fnCollection(&collection))) {
                IMFSensorProfile* profile = nullptr;
                if (fnProfile && SUCCEEDED(fnProfile(KSCAMERAPROFILE_Legacy, 0, nullptr, &profile))) {
                    profile->AddProfileFilter(0, L"((RES==;FRT<=30,1;SUT==))");
                    collection->AddProfile(profile);
                    profile->Release();
                }
                if (fnProfile && SUCCEEDED(fnProfile(KSCAMERAPROFILE_HighFrameRate, 0, nullptr, &profile))) {
                    profile->AddProfileFilter(0, L"((RES==;FRT>=60,1;SUT==))");
                    collection->AddProfile(profile);
                    profile->Release();
                }
                m_store->SetUnknown(MF_DEVICEMFT_SENSORPROFILE_COLLECTION, collection);
                if (collection) collection->Release();
            }
        } else {
            hrLocal = E_NOINTERFACE;
        }

        HRESULT pdhr = E_FAIL;
        if (m_stream && m_stream->m_desc) {
            IMFStreamDescriptor* desc = nullptr;
            HRESULT hr = m_stream->GetStreamDescriptor(&desc);
            if (SUCCEEDED(hr)) pdhr = MFCreatePresentationDescriptor(1, &desc, &m_descriptor);
            if (desc) desc->Release();
            if (SUCCEEDED(pdhr)) {
                m_descriptor->SelectStream(0);
                hr = MFCreateEventQueue(&m_queue);
            }
        }
        Log("source init pd hr=0x%08x", pdhr);
    }
    ~XtionSource() {
        Log("source destroyed");
        if (m_queue) { m_queue->Shutdown(); m_queue->Release(); }
        if (m_descriptor) m_descriptor->Release();
        if (m_stream) m_stream->Release();
        if (m_store) m_store->Release();
        DeleteCriticalSection(&m_cs);
        g_objects--;
    }

    IFACEMETHODIMP QueryInterface(REFIID riid, void** ppv) {
        if (!ppv) return E_POINTER;
        *ppv = nullptr;
        if (riid == __uuidof(IUnknown)) {
            *ppv = static_cast<IUnknown*>(static_cast<IMFMediaEventGenerator*>(this));
        } else if (riid == __uuidof(IMFMediaEventGenerator)) {
            *ppv = static_cast<IMFMediaEventGenerator*>(this);
        } else if (riid == __uuidof(IMFMediaSource)) {
            *ppv = static_cast<IMFMediaSource*>(this);
        } else if (riid == __uuidof(IMFMediaSourceEx)) {
            *ppv = static_cast<IMFMediaSourceEx*>(this);
        } else if (riid == __uuidof(IMFAttributes)) {
            *ppv = static_cast<IMFAttributes*>(this);
        } else if (riid == __uuidof(IMFGetService)) {
            *ppv = static_cast<IMFGetService*>(this);
        } else if (riid == __uuidof(IMFSampleAllocatorControl)) {
            *ppv = static_cast<IMFSampleAllocatorControl*>(this);
        } else if (riid == __uuidof(IKsControl)) {
            *ppv = static_cast<IKsControl*>(this);
        } else {
            char iid[64];
            StringCchPrintfA(iid, 64, "%08lx-%04lx-%04lx-%02x%02x%02x%02x%02x%02x%02x%02x",
                             riid.Data1, riid.Data2, riid.Data3, riid.Data4[0], riid.Data4[1],
                             riid.Data4[2], riid.Data4[3], riid.Data4[4], riid.Data4[5],
                             riid.Data4[6], riid.Data4[7]);
            Log("source QI fail iid=%s", iid);
            return E_NOINTERFACE;
        }
        AddRef();
        return S_OK;
    }
    IFACEMETHODIMP_(ULONG) AddRef() { return InterlockedIncrement(&m_ref); }
    IFACEMETHODIMP_(ULONG) Release() {
        LONG r = InterlockedDecrement(&m_ref);
        if (r == 0) delete this;
        return r;
    }

    ATTR_FORWARDS
    EVENT_FWD

    // IMFMediaSource
    IFACEMETHODIMP GetCharacteristics(DWORD* pdwCharacteristics) override {
        if (!pdwCharacteristics) return E_POINTER;
        *pdwCharacteristics = MFMEDIASOURCE_IS_LIVE;
        return S_OK;
    }
    IFACEMETHODIMP CreatePresentationDescriptor(IMFPresentationDescriptor** ppPresentationDescriptor) override {
        if (!ppPresentationDescriptor) return E_POINTER;
        if (!m_descriptor) return MF_E_SHUTDOWN;
        return m_descriptor->Clone(ppPresentationDescriptor);
    }
    IFACEMETHODIMP Pause() override { return MF_E_INVALID_STATE_TRANSITION; }
    IFACEMETHODIMP Shutdown() override {
        EnterCriticalSection(&m_cs);
        m_shutdown = true;
        if (m_queue) { m_queue->Shutdown(); m_queue->Release(); m_queue = nullptr; }
        LeaveCriticalSection(&m_cs);
        if (m_stream) {
            EnterCriticalSection(&m_stream->m_cs);
            if (m_stream->m_queue) m_stream->m_queue->Shutdown();
            m_stream->m_shm.Close();
            LeaveCriticalSection(&m_stream->m_cs);
        }
        Log("source shutdown");
        return S_OK;
    }
    IFACEMETHODIMP Start(IMFPresentationDescriptor* pPresentationDescriptor,
                         const GUID* pguidTimeFormat, const PROPVARIANT* pvarStartPosition) override {
        if (!pPresentationDescriptor || !pvarStartPosition) return E_POINTER;
        if (pguidTimeFormat && *pguidTimeFormat != GUID_NULL) return E_INVALIDARG;
        if (m_shutdown) return MF_E_SHUTDOWN;

        DWORD count = 0;
        pPresentationDescriptor->GetStreamDescriptorCount(&count);
        HRESULT hr = S_OK;
        for (DWORD i = 0; i < count && SUCCEEDED(hr); ++i) {
            BOOL selected = FALSE;
            IMFStreamDescriptor* desc = nullptr;
            hr = pPresentationDescriptor->GetStreamDescriptorByIndex(i, &selected, &desc);
            if (SUCCEEDED(hr)) {
                EnterCriticalSection(&m_cs);
                bool running = m_state_running;
                LeaveCriticalSection(&m_cs);
                if (selected && !running) {
                    IMFMediaType* type = nullptr;
                    IMFMediaTypeHandler* handler = nullptr;
                    if (SUCCEEDED(desc->GetMediaTypeHandler(&handler)) &&
                        SUCCEEDED(handler->GetCurrentMediaType(&type))) {
                        hr = m_stream->OnStart(type);
                        type->Release();
                    }
                    (void)handler;
                    if (handler) handler->Release();
                    hr = m_queue->QueueEventParamUnk(MENewStream, GUID_NULL, S_OK,
                        static_cast<IUnknown*>(static_cast<IMFMediaEventGenerator*>(m_stream)));
                } else if (!selected && running) {
                    hr = m_stream->OnStop();
                }
            }
            if (desc) desc->Release();
        }
        EnterCriticalSection(&m_cs);
        PROPVARIANT time;
        InitPropVariantFromInt64(MFGetSystemTime(), &time);
        hr = m_queue->QueueEventParamVar(MESourceStarted, GUID_NULL, S_OK, &time);
        m_state_running = true;
        PropVariantClear(&time);
        LeaveCriticalSection(&m_cs);
        Log("source started");
        return hr;
    }
    IFACEMETHODIMP Stop() override {
        EnterCriticalSection(&m_cs);
        m_state_running = false;
        PROPVARIANT time;
        InitPropVariantFromInt64(MFGetSystemTime(), &time);
        HRESULT hr = m_queue->QueueEventParamVar(MESourceStopped, GUID_NULL, S_OK, &time);
        PropVariantClear(&time);
        LeaveCriticalSection(&m_cs);
        m_stream->OnStop();
        Log("source stopped");
        return hr;
    }

    // IMFMediaSourceEx

    // IKsControl (required by the frame server camera-control channel)
    HRESULT WINAPI KsProperty(PKSPROPERTY Property, ULONG PropertyLength,
                              LPVOID PropertyData, ULONG DataLength, ULONG* BytesReturned) {
        (void)Property; (void)PropertyLength; (void)PropertyData; (void)DataLength;
        if (BytesReturned) *BytesReturned = 0;
        return HRESULT_FROM_WIN32(ERROR_SET_NOT_FOUND);
    }
    HRESULT WINAPI KsMethod(PKSMETHOD Method, ULONG MethodLength,
                            LPVOID MethodData, ULONG DataLength, ULONG* BytesReturned) {
        (void)Method; (void)MethodLength; (void)MethodData; (void)DataLength;
        if (BytesReturned) *BytesReturned = 0;
        return HRESULT_FROM_WIN32(ERROR_SET_NOT_FOUND);
    }
    HRESULT WINAPI KsEvent(PKSEVENT Event, ULONG EventLength,
                           LPVOID EventData, ULONG DataLength, ULONG* BytesReturned) {
        (void)Event; (void)EventLength; (void)EventData; (void)DataLength;
        if (BytesReturned) *BytesReturned = 0;
        return HRESULT_FROM_WIN32(ERROR_SET_NOT_FOUND);
    }
    IFACEMETHODIMP GetSourceAttributes(IMFAttributes** ppAttributes) override {
        if (!ppAttributes) return E_POINTER;
        *ppAttributes = m_store;
        m_store->AddRef();
        Log("source GetSourceAttributes");
        return S_OK;
    }
    IFACEMETHODIMP GetStreamAttributes(DWORD dwStreamIdentifier, IMFAttributes** ppAttributes) override {
        if (!ppAttributes) return E_POINTER;
        *ppAttributes = m_stream->m_store;
        m_stream->m_store->AddRef();
        Log("source GetStreamAttributes id=%lu", dwStreamIdentifier);
        return S_OK;
    }
    IFACEMETHODIMP SetD3DManager(IUnknown* pManager) override {
        // CPU samples only; the GPU manager is intentionally ignored.
        (void)pManager;
        Log("source SetD3DManager (ignored)");
        return S_OK;
    }

    // IMFGetService
    IFACEMETHODIMP GetService(REFGUID guidService, REFIID riid, LPVOID* ppvObject) override {
        (void)guidService;
        (void)riid;
        (void)ppvObject;
        Log("source GetService unsupported");
        return MF_E_UNSUPPORTED_SERVICE;
    }

    // IMFSampleAllocatorControl
    IFACEMETHODIMP SetDefaultAllocator(DWORD dwOutputStreamID, IUnknown* pAllocator) override {
        Log("source SetDefaultAllocator");
        if (!pAllocator) return E_POINTER;
        IMFVideoSampleAllocatorEx* alloc = nullptr;
        HRESULT hr = pAllocator->QueryInterface(__uuidof(IMFVideoSampleAllocatorEx), (void**)&alloc);
        if (SUCCEEDED(hr)) {
            IMFMediaType* current = nullptr;
            IMFMediaTypeHandler* handler = nullptr;
            IMFPresentationDescriptor* pd = GetSelfPD();
            if (pd) {
                BOOL sel = FALSE;
                IMFStreamDescriptor* sd = nullptr;
                if (SUCCEEDED(pd->GetStreamDescriptorByIndex(0, &sel, &sd)) &&
                    SUCCEEDED(sd->GetMediaTypeHandler(&handler)) &&
                    SUCCEEDED(handler->GetCurrentMediaType(&current))) {
                    alloc->InitializeSampleAllocator(6, current);
                }
                if (sd) sd->Release();
                if (handler) handler->Release();
                if (pd) pd->Release();
            }
            EnterCriticalSection(&m_stream->m_cs);
            if (m_stream->m_allocator) m_stream->m_allocator->Release();
            m_stream->m_allocator = alloc;
            LeaveCriticalSection(&m_stream->m_cs);
        }
        (void)dwOutputStreamID;
        return hr;
    }
    IFACEMETHODIMP GetAllocatorUsage(DWORD dwOutputStreamID, DWORD* pdwInputStreamID,
                                    MFSampleAllocatorUsage* peUsage) override {
        if (!pdwInputStreamID || !peUsage) return E_POINTER;
        *pdwInputStreamID = dwOutputStreamID;
        *peUsage = MFSampleAllocatorUsage_UsesProvidedAllocator;
        return S_OK;
    }

    IMFPresentationDescriptor* GetSelfPD() {
        IMFPresentationDescriptor* pd = nullptr;
        if (m_descriptor && SUCCEEDED(m_descriptor->Clone(&pd))) return pd;
        return nullptr;
    }

};

// ------------------------------------------------------------- activator
struct XtionActivator : IMFActivate {
  public:
    LONG m_ref = 1;
    IMFAttributes* m_store = nullptr;
    XtionSource* m_source = nullptr;
    int m_index;

    XtionActivator(int index) : m_index(index) {
        Log("activator created");
        g_objects++;
        MFCreateAttributes(&m_store, 4);
        // no MF_VIRTUALCAMERA_* attrs here: the pipeline copies activator attrs
        // onto the source, where PROVIDE_ASSOCIATED=1 makes it demand an
        // IMFCollection of associated sources we don't offer - aborts before Start.
    }
    ~XtionActivator() {
        Log("activator destroyed");
        // Only drop our reference: the pipeline that activated the source still
        // uses it (shutting it down here aborted every frame-server start).
        if (m_source) m_source->Release();
        if (m_store) m_store->Release();
        g_objects--;
    }

    IFACEMETHODIMP QueryInterface(REFIID riid, void** ppv) {
        if (!ppv) return E_POINTER;
        *ppv = nullptr;
        if (riid == __uuidof(IUnknown)) {
            *ppv = static_cast<IUnknown*>(static_cast<IMFAttributes*>(this));
        } else if (riid == __uuidof(IMFAttributes)) {
            *ppv = static_cast<IMFAttributes*>(this);
        } else if (riid == __uuidof(IMFActivate)) {
            *ppv = static_cast<IMFActivate*>(this);
        } else {
            char iid[64];
            StringCchPrintfA(iid, 64, "%08lx-%04lx-%04lx-%02x%02x%02x%02x%02x%02x%02x%02x",
                             riid.Data1, riid.Data2, riid.Data3, riid.Data4[0], riid.Data4[1],
                             riid.Data4[2], riid.Data4[3], riid.Data4[4], riid.Data4[5],
                             riid.Data4[6], riid.Data4[7]);
            Log("activator QI fail iid=%s", iid);
            return E_NOINTERFACE;
        }
        AddRef();
        return S_OK;
    }
    IFACEMETHODIMP_(ULONG) AddRef() { return InterlockedIncrement(&m_ref); }
    IFACEMETHODIMP_(ULONG) Release() {
        LONG r = InterlockedDecrement(&m_ref);
        if (r == 0) delete this;
        return r;
    }

    ATTR_FORWARDS

    IFACEMETHODIMP ActivateObject(REFIID riid, void** ppv) override {
        Log("activate");
        if (!ppv) return E_POINTER;
        *ppv = nullptr;
        if (!m_source) m_source = new XtionSource(m_index);
        if (!m_source) return E_OUTOFMEMORY;
        HRESULT hr = m_source->QueryInterface(riid, ppv);
        Log("activate riid -> 0x%08x", hr);
        return hr;
    }
    IFACEMETHODIMP ShutdownObject() override {
        Log("ShutdownObject");
        if (m_source) {
            m_source->Shutdown();
            m_source->Release();
            m_source = nullptr;
        }
        return S_OK;
    }
    IFACEMETHODIMP DetachObject() override {
        Log("DetachObject");
        m_source = nullptr;
        return S_OK;
    }
};

// ------------------------------------------------------------ class factory + dll
class XtionFactory : public IClassFactory {
  public:
    LONG m_ref = 1;
    int m_index = 0;
    IFACEMETHODIMP QueryInterface(REFIID riid, void** ppv) {
        if (!ppv) return E_POINTER;
        if (riid == __uuidof(IUnknown)) *ppv = static_cast<IUnknown*>(this);
        else if (riid == __uuidof(IClassFactory)) *ppv = static_cast<IClassFactory*>(this);
        else { *ppv = nullptr; return E_NOINTERFACE; }
        AddRef();
        return S_OK;
    }
    IFACEMETHODIMP_(ULONG) AddRef() { return InterlockedIncrement(&m_ref); }
    IFACEMETHODIMP_(ULONG) Release() {
        LONG r = InterlockedDecrement(&m_ref);
        if (r == 0) delete this;
        return r;
    }
    IFACEMETHODIMP CreateInstance(IUnknown* pUnkOuter, REFIID riid, void** ppvObject) override {
        Log("factory create");
        if (!ppvObject) return E_POINTER;
        *ppvObject = nullptr;
        if (pUnkOuter) return CLASS_E_NOAGGREGATION;
        XtionActivator* activator = new XtionActivator(m_index);
        HRESULT hr = activator->QueryInterface(riid, ppvObject);
        activator->Release();
        return hr;
    }
    IFACEMETHODIMP LockServer(BOOL) override { return S_OK; }
};

static LONG g_locks = 0;

BOOL APIENTRY DllMain(HMODULE inst, DWORD reason, LPVOID) {
    if (reason == DLL_PROCESS_ATTACH) {
        DisableThreadLibraryCalls(inst);
        InitializeCriticalSection(&g_logcs);
        g_hmodule = inst;
        // Writable by LOCAL SERVICE (the frame server); admin-setup.ps1 creates it.
        char logPath[MAX_PATH];
        if (ExpandEnvironmentStringsA("%ProgramData%\\XtionWebcam\\mfsource.log", logPath, MAX_PATH))
            g_log = _fsopen(logPath, "a", _SH_DENYNO);
        g_objects++;
    } else if (reason == DLL_PROCESS_DETACH) {
        if (g_log) { fclose(g_log); g_log = nullptr; }
        DeleteCriticalSection(&g_logcs);
        g_objects--;
    }
    return TRUE;
}

STDAPI DllCanUnloadNow() {
    return (g_objects == 0 && g_locks == 0) ? S_OK : S_FALSE;
}

STDAPI DllGetClassObject(REFCLSID rclsid, REFIID riid, LPVOID* ppv) {
    if (!ppv) return E_POINTER;
    *ppv = nullptr;
    int index = CamIndex(rclsid);
    if (index < 0) return CLASS_E_CLASSNOTAVAILABLE;
    static XtionFactory factories[MAX_CAMS];
    factories[index].m_index = index;
    return factories[index].QueryInterface(riid, ppv);
}

static void ClsidString(int index, wchar_t* out, size_t n) {
    GUID c = CamClsid(index);
    StringCchPrintfW(out, n, L"{%08lX-%04X-%04X-%02X%02X-%02X%02X%02X%02X%02X%02X}",
                     c.Data1, c.Data2, c.Data3, c.Data4[0], c.Data4[1], c.Data4[2], c.Data4[3],
                     c.Data4[4], c.Data4[5], c.Data4[6], c.Data4[7]);
}

// HKLM: the frame server (LOCAL SERVICE) only sees machine registrations.
STDAPI DllRegisterServer() {
    wchar_t path[MAX_PATH];
    GetModuleFileNameW(g_hmodule, path, MAX_PATH);
    HRESULT hr = S_OK;
    for (int i = 0; i < MAX_CAMS && SUCCEEDED(hr); ++i) {
        wchar_t clsid[64], key[256];
        ClsidString(i, clsid, 64);
        StringCchPrintfW(key, 256, L"Software\\Classes\\CLSID\\%s\\InprocServer32", clsid);
        HKEY k = nullptr;
        hr = HRESULT_FROM_WIN32(RegCreateKeyExW(HKEY_LOCAL_MACHINE, key, 0, nullptr, 0,
                                                KEY_WRITE, nullptr, &k, nullptr));
        if (SUCCEEDED(hr)) {
            hr = HRESULT_FROM_WIN32(RegSetValueExW(k, nullptr, 0, REG_SZ, (const BYTE*)path,
                                                   (DWORD)((wcslen(path) + 1) * sizeof(wchar_t))));
            RegSetValueExW(k, L"ThreadingModel", 0, REG_SZ, (const BYTE*)L"Both", 5 * sizeof(wchar_t));
            RegCloseKey(k);
        }
    }
    Log("DllRegisterServer hr=0x%08x", hr);
    return hr;
}

STDAPI DllUnregisterServer() {
    for (int i = 0; i < MAX_CAMS; ++i) {
        wchar_t clsid[64], key[256];
        ClsidString(i, clsid, 64);
        StringCchPrintfW(key, 256, L"Software\\Classes\\CLSID\\%s", clsid);
        RegDeleteTreeW(HKEY_LOCAL_MACHINE, key);
    }
    return S_OK;
}
