// Xtion Virtual Camera - a self-contained DirectShow source filter.
//
// It reads RGB32 frames from the named shared mapping "Local\XtionVirtualCam"
// (written by xtion_webcam.vcam) and presents them as a webcam device.
// User-mode only: no kernel driver, no signing, per-user registration.

#include <windows.h>
#include <dshow.h>
#include <strmif.h>
#include <uuids.h>
#include <mmsystem.h>
#include <stdio.h>
#include <stdarg.h>
#include <string.h>
#include <new>

#pragma comment(lib, "strmiids.lib")
#pragma comment(lib, "quartz.lib")
#pragma comment(lib, "ole32.lib")
#pragma comment(lib, "uuid.lib")
#pragma comment(lib, "winmm.lib")

static const GUID CLSID_XtionVirtualCam =
    {0x0011a4f2, 0x9e41, 0x4c8b, {0x9f, 0x2d, 0x5a, 0x6e, 0x1c, 0x0d, 0x8b, 0x71}};

static const wchar_t* FILTER_NAME = L"Xtion Virtual Camera";
// One CLSID per camera: the last byte carries the device index (0..MAX_CAMS-1).
static const int MAX_CAMS = 4;
static int CamIndex(REFCLSID c) {
    GUID base = CLSID_XtionVirtualCam;
    base.Data4[7] = c.Data4[7];
    int i = c.Data4[7] - CLSID_XtionVirtualCam.Data4[7];
    return (base == c && i >= 0 && i < MAX_CAMS) ? i : -1;
}
// Camera 0 keeps the original mapping name; camera N reads Local\XtionVirtualCamN.
static void MapName(int index, char* out, size_t n) {
    if (index == 0) strcpy_s(out, n, "Local\\XtionVirtualCam");
    else sprintf_s(out, n, "Local\\XtionVirtualCam%d", index);
}
static const DWORD SHM_MAGIC = 0x32565458;  // "XTV2"

static LONG g_objects = 0;

static bool LogEnabled() {
    static int state = -1;
    if (state == -1)
        state = GetFileAttributesA("C:\\dev\\xtion-to-webcam\\driver\\vcam_log.on") !=
                INVALID_FILE_ATTRIBUTES ? 1 : 0;
    return state != 0;
}

static void Log(const char* fmt, ...) {
    if (!LogEnabled()) return;
    FILE* f = nullptr;
    if (fopen_s(&f, "C:\\dev\\xtion-to-webcam\\driver\\vcam.log", "a") != 0 || !f) return;
    fprintf(f, "[%lu] ", GetCurrentProcessId());
    va_list ap;
    va_start(ap, fmt);
    vfprintf(f, fmt, ap);
    va_end(ap);
    fprintf(f, "\n");
    fclose(f);
}

#pragma pack(push, 4)
struct ShmHeader {  // must match XtionMFSource.cpp and xtion_webcam/vcam.py
    DWORD magic, width, height, fps, seq, frameIndex;
    ULONGLONG captureTime, deviceTime;
    DWORD reqWidth, reqHeight;
};
#pragma pack(pop)

struct Dims { int w, h, fps; };

static Dims ReadDims(const char* mapName) {
    Dims d = {640, 480, 30};
    HANDLE h = OpenFileMappingA(FILE_MAP_READ, FALSE, mapName);
    if (!h) return d;
    const ShmHeader* s = (const ShmHeader*)MapViewOfFile(h, FILE_MAP_READ, 0, 0, sizeof(ShmHeader));
    if (s) {
        if (s->magic == SHM_MAGIC && s->width >= 16 && s->height >= 16 && s->fps > 0) {
            d.w = (int)s->width;
            d.h = (int)s->height;
            d.fps = (int)s->fps;
        }
        UnmapViewOfFile(s);
    }
    CloseHandle(h);
    return d;
}

static void FreeMediaType(AM_MEDIA_TYPE& mt) {
    if (mt.cbFormat && mt.pbFormat) CoTaskMemFree(mt.pbFormat);
    if (mt.pUnk) mt.pUnk->Release();
    ZeroMemory(&mt, sizeof(mt));
}

static HRESULT CopyMediaType(AM_MEDIA_TYPE* dst, const AM_MEDIA_TYPE* src) {
    *dst = *src;
    if (src->cbFormat && src->pbFormat) {
        dst->pbFormat = (BYTE*)CoTaskMemAlloc(src->cbFormat);
        if (!dst->pbFormat) { ZeroMemory(dst, sizeof(*dst)); return E_OUTOFMEMORY; }
        CopyMemory(dst->pbFormat, src->pbFormat, src->cbFormat);
    }
    if (src->pUnk) src->pUnk->AddRef();
    return S_OK;
}

static HRESULT MakeVideoType(AM_MEDIA_TYPE& mt, const Dims& d, int bpp) {
    ZeroMemory(&mt, sizeof(mt));
    mt.majortype = MEDIATYPE_Video;
    mt.subtype = bpp == 24 ? MEDIASUBTYPE_RGB24 : MEDIASUBTYPE_RGB32;
    mt.formattype = FORMAT_VideoInfo;
    mt.bFixedSizeSamples = TRUE;
    mt.bTemporalCompression = FALSE;
    mt.lSampleSize = (ULONG)d.w * d.h * (bpp / 8);
    mt.pbFormat = (BYTE*)CoTaskMemAlloc(sizeof(VIDEOINFOHEADER));
    if (!mt.pbFormat) return E_OUTOFMEMORY;
    mt.cbFormat = sizeof(VIDEOINFOHEADER);
    VIDEOINFOHEADER* v = (VIDEOINFOHEADER*)mt.pbFormat;
    ZeroMemory(v, sizeof(*v));
    v->AvgTimePerFrame = 10000000LL / d.fps;
    v->bmiHeader.biSize = sizeof(BITMAPINFOHEADER);
    v->bmiHeader.biWidth = d.w;
    v->bmiHeader.biHeight = d.h;  // bottom-up: the streaming thread flips rows
    v->bmiHeader.biPlanes = 1;
    v->bmiHeader.biBitCount = (WORD)bpp;
    v->bmiHeader.biCompression = BI_RGB;
    v->bmiHeader.biSizeImage = (DWORD)d.w * d.h * (bpp / 8);
    return S_OK;
}

// Returns 32 or 24 for a supported type, 0 otherwise.
static int OurBitCount(const AM_MEDIA_TYPE* mt, const char* mapName) {
    if (!mt || mt->majortype != MEDIATYPE_Video || mt->formattype != FORMAT_VideoInfo ||
        !mt->pbFormat || mt->cbFormat < sizeof(VIDEOINFOHEADER)) return 0;
    const BITMAPINFOHEADER& b = ((const VIDEOINFOHEADER*)mt->pbFormat)->bmiHeader;
    int h = b.biHeight < 0 ? -(int)b.biHeight : (int)b.biHeight;
    Dims d = ReadDims(mapName);
    if ((int)b.biWidth != d.w || h != d.h || b.biCompression != BI_RGB) return 0;
    if (b.biBitCount == 32 && mt->subtype == MEDIASUBTYPE_RGB32) return 32;
    if (b.biBitCount == 24 && mt->subtype == MEDIASUBTYPE_RGB24) return 24;
    return 0;
}

class Filter;

// --------------------------------------------------------------------------
class Pin : public IPin, public IAMStreamConfig, public IKsPropertySet {
  public:
    Pin(Filter* f, const GUID& category, const wchar_t* name)
        : m_ref(1), m_filter(f), m_connected(nullptr), m_memIn(nullptr), m_alloc(nullptr),
          m_hasMt(false), m_bpp(32), m_category(category), m_name(name) {
        g_objects++;
        InitializeCriticalSection(&m_cs);
    }
    ~Pin() {
        Disconnect();
        DeleteCriticalSection(&m_cs);
        g_objects--;
    }

    IFACEMETHODIMP QueryInterface(REFIID riid, void** ppv);
    IFACEMETHODIMP_(ULONG) AddRef() { return InterlockedIncrement(&m_ref); }
    IFACEMETHODIMP_(ULONG) Release() {
        LONG r = InterlockedDecrement(&m_ref);
        if (r == 0) delete this;
        return r;
    }

    // IPin
    IFACEMETHODIMP Connect(IPin* pReceivePin, const AM_MEDIA_TYPE* pmt);
    IFACEMETHODIMP ReceiveConnection(IPin*, const AM_MEDIA_TYPE*) { return E_UNEXPECTED; }
    IFACEMETHODIMP Disconnect();
    IFACEMETHODIMP ConnectedTo(IPin** pPin);
    IFACEMETHODIMP ConnectionMediaType(AM_MEDIA_TYPE* pmt);
    IFACEMETHODIMP QueryPinInfo(PIN_INFO* pInfo);
    IFACEMETHODIMP QueryDirection(PIN_DIRECTION* pDir) { *pDir = PINDIR_OUTPUT; return S_OK; }
    IFACEMETHODIMP QueryId(LPWSTR* Id);
    IFACEMETHODIMP QueryAccept(const AM_MEDIA_TYPE* pmt) { return OurBitCount(pmt, m_map) ? S_OK : S_FALSE; }
    IFACEMETHODIMP EnumMediaTypes(IEnumMediaTypes** ppEnum);
    IFACEMETHODIMP QueryInternalConnections(IPin**, ULONG*) { return E_NOTIMPL; }
    IFACEMETHODIMP EndOfStream() { return S_OK; }
    IFACEMETHODIMP BeginFlush() { return S_OK; }
    IFACEMETHODIMP EndFlush() { return S_OK; }
    IFACEMETHODIMP NewSegment(REFERENCE_TIME, REFERENCE_TIME, double) { return S_OK; }

    // IAMStreamConfig
    IFACEMETHODIMP SetFormat(AM_MEDIA_TYPE* pmt);
    IFACEMETHODIMP GetFormat(AM_MEDIA_TYPE** ppmt);
    IFACEMETHODIMP GetNumberOfCapabilities(int* piCount, int* piSize);
    IFACEMETHODIMP GetStreamCaps(int iIndex, AM_MEDIA_TYPE** ppmt, BYTE* pSCC);

    // IKsPropertySet: report the pin category the capture graph builder looks for.
    IFACEMETHODIMP Set(REFGUID, DWORD, LPVOID, DWORD, LPVOID, DWORD) { return E_NOTIMPL; }
    IFACEMETHODIMP Get(REFGUID guidPropSet, DWORD dwPropID, LPVOID, DWORD, LPVOID pPropData,
                       DWORD cbPropData, DWORD* pcbReturned) {
        if (guidPropSet != AMPROPSETID_Pin) return E_PROP_SET_UNSUPPORTED;
        if (dwPropID != AMPROPERTY_PIN_CATEGORY) return E_PROP_ID_UNSUPPORTED;
        if (pcbReturned) *pcbReturned = sizeof(GUID);
        if (!pPropData) return S_OK;
        if (cbPropData < sizeof(GUID)) return E_UNEXPECTED;
        *(GUID*)pPropData = m_category;
        return S_OK;
    }
    IFACEMETHODIMP QuerySupported(REFGUID guidPropSet, DWORD dwPropID, DWORD* pTypeSupport) {
        if (guidPropSet != AMPROPSETID_Pin) return E_PROP_SET_UNSUPPORTED;
        if (dwPropID != AMPROPERTY_PIN_CATEGORY) return E_PROP_ID_UNSUPPORTED;
        if (pTypeSupport) *pTypeSupport = KSPROPERTY_SUPPORT_GET;
        return S_OK;
    }

    void Deliver(const BYTE* topDown, int w, int h, int fps, LONGLONG index);

    char m_map[64] = "Local\\XtionVirtualCam";  // set by the owning filter

  private:
    LONG m_ref;
    Filter* m_filter;
    IPin* m_connected;
    IMemInputPin* m_memIn;
    IMemAllocator* m_alloc;
    AM_MEDIA_TYPE m_mt;
    bool m_hasMt;
    int m_bpp;
    GUID m_category;
    const wchar_t* m_name;
    CRITICAL_SECTION m_cs;
};

// --------------------------------------------------------------------------
class Filter : public IBaseFilter, public IAMFilterMiscFlags {
  public:
    Filter(int index) : m_ref(1), m_state(State_Stopped), m_clock(nullptr), m_graph(nullptr), m_thread(nullptr),
               m_running(false), m_index(index) {
        g_objects++;
        MapName(index, m_map, sizeof(m_map));
        m_pin = new (std::nothrow) Pin(this, PIN_CATEGORY_CAPTURE, L"Capture");
        m_pin2 = new (std::nothrow) Pin(this, PIN_CATEGORY_PREVIEW, L"Preview");
        if (m_pin) strcpy_s(m_pin->m_map, m_map);
        if (m_pin2) strcpy_s(m_pin2->m_map, m_map);
        InitializeCriticalSection(&m_cs);
    }
    ~Filter() {
        Stop();
        if (m_pin) m_pin->Release();
        if (m_pin2) m_pin2->Release();
        if (m_clock) m_clock->Release();
        DeleteCriticalSection(&m_cs);
        g_objects--;
    }

    IFACEMETHODIMP QueryInterface(REFIID riid, void** ppv);
    IFACEMETHODIMP_(ULONG) AddRef() { return InterlockedIncrement(&m_ref); }
    IFACEMETHODIMP_(ULONG) Release() {
        LONG r = InterlockedDecrement(&m_ref);
        if (r == 0) delete this;
        return r;
    }

    // IPersist / IMediaFilter / IBaseFilter
    IFACEMETHODIMP GetClassID(CLSID* pClsid) {
        *pClsid = CLSID_XtionVirtualCam;
        pClsid->Data4[7] = (BYTE)(pClsid->Data4[7] + m_index);
        return S_OK;
    }
    int m_index;
    char m_map[64];
    IFACEMETHODIMP Stop();
    IFACEMETHODIMP Pause();
    IFACEMETHODIMP Run(REFERENCE_TIME start);
    IFACEMETHODIMP GetState(DWORD msTimeout, FILTER_STATE* pState) { *pState = m_state; return S_OK; }
    IFACEMETHODIMP SetSyncSource(IReferenceClock* pClock);
    IFACEMETHODIMP GetSyncSource(IReferenceClock** ppClock);
    IFACEMETHODIMP EnumPins(IEnumPins** ppEnum);
    IFACEMETHODIMP FindPin(LPCWSTR Id, IPin** ppPin);
    IFACEMETHODIMP QueryFilterInfo(FILTER_INFO* pInfo);
    IFACEMETHODIMP JoinFilterGraph(IFilterGraph* pGraph, LPCWSTR pName);
    IFACEMETHODIMP QueryVendorInfo(LPWSTR* pVendorInfo);
    IFACEMETHODIMP_(ULONG) GetMiscFlags() { return AM_FILTER_MISC_FLAGS_IS_SOURCE; }

    Pin* GetPin() { return m_pin; }
    Pin* GetPin2() { return m_pin2; }

  private:
    static DWORD WINAPI ThreadProc(LPVOID self);
    void StartThread();
    void StopThread();

    LONG m_ref;
    FILTER_STATE m_state;
    IReferenceClock* m_clock;
    IFilterGraph* m_graph;
    Pin* m_pin;
    Pin* m_pin2;
    HANDLE m_thread;
    volatile bool m_running;
    CRITICAL_SECTION m_cs;
};

// --------------------------------------------------------------------------
class EnumPins : public IEnumPins {
  public:
    EnumPins(IPin* a, IPin* b) : m_ref(1), m_pos(0) {
        m_pins[0] = a;
        m_pins[1] = b;
        a->AddRef();
        b->AddRef();
        g_objects++;
    }
    ~EnumPins() {
        m_pins[0]->Release();
        m_pins[1]->Release();
        g_objects--;
    }
    IFACEMETHODIMP QueryInterface(REFIID riid, void** ppv) {
        if (!ppv) return E_POINTER;
        if (riid == IID_IUnknown || riid == IID_IEnumPins) { *ppv = this; AddRef(); return S_OK; }
        *ppv = nullptr;
        return E_NOINTERFACE;
    }
    IFACEMETHODIMP_(ULONG) AddRef() { return InterlockedIncrement(&m_ref); }
    IFACEMETHODIMP_(ULONG) Release() {
        LONG r = InterlockedDecrement(&m_ref);
        if (r == 0) delete this;
        return r;
    }
    IFACEMETHODIMP Next(ULONG c, IPin** ppPins, ULONG* fetched) {
        ULONG n = 0;
        while (n < c && m_pos < 2) {
            ppPins[n] = m_pins[m_pos];
            m_pins[m_pos]->AddRef();
            ++n;
            ++m_pos;
        }
        if (fetched) *fetched = n;
        return n == c ? S_OK : S_FALSE;
    }
    IFACEMETHODIMP Skip(ULONG c) { if (m_pos + c > 2) { m_pos = 2; return S_FALSE; } m_pos += c; return S_OK; }
    IFACEMETHODIMP Reset() { m_pos = 0; return S_OK; }
    IFACEMETHODIMP Clone(IEnumPins** ppEnum) {
        EnumPins* e = new (std::nothrow) EnumPins(m_pins[0], m_pins[1]);
        if (!e) return E_OUTOFMEMORY;
        e->m_pos = m_pos;
        *ppEnum = e;
        return S_OK;
    }

  private:
    LONG m_ref;
    ULONG m_pos;
    IPin* m_pins[2];
};

class EnumMediaTypes : public IEnumMediaTypes {
  public:
    EnumMediaTypes(ULONG pos, const char* mapName) : m_ref(1), m_pos(pos) {
        g_objects++;
        strcpy_s(m_map, mapName);
    }
    char m_map[64];
    ~EnumMediaTypes() { g_objects--; }
    IFACEMETHODIMP QueryInterface(REFIID riid, void** ppv) {
        if (!ppv) return E_POINTER;
        if (riid == IID_IUnknown || riid == IID_IEnumMediaTypes) { *ppv = this; AddRef(); return S_OK; }
        *ppv = nullptr;
        return E_NOINTERFACE;
    }
    IFACEMETHODIMP_(ULONG) AddRef() { return InterlockedIncrement(&m_ref); }
    IFACEMETHODIMP_(ULONG) Release() {
        LONG r = InterlockedDecrement(&m_ref);
        if (r == 0) delete this;
        return r;
    }
    IFACEMETHODIMP Next(ULONG c, AM_MEDIA_TYPE** ppmt, ULONG* fetched) {
        ULONG n = 0;
        if (c && m_pos < 2) {
            Dims d = ReadDims(m_map);
            AM_MEDIA_TYPE* mt = (AM_MEDIA_TYPE*)CoTaskMemAlloc(sizeof(AM_MEDIA_TYPE));
            if (!mt) return E_OUTOFMEMORY;
            if (FAILED(MakeVideoType(*mt, d, m_pos == 0 ? 32 : 24))) {
                CoTaskMemFree(mt);
                return E_OUTOFMEMORY;
            }
            ppmt[0] = mt;
            m_pos = 2;
            n = 1;
        }
        if (fetched) *fetched = n;
        return n == c ? S_OK : S_FALSE;
    }
    IFACEMETHODIMP Skip(ULONG c) { if (m_pos + c > 2) { m_pos = 2; return S_FALSE; } m_pos += c; return S_OK; }
    IFACEMETHODIMP Reset() { m_pos = 0; return S_OK; }
    IFACEMETHODIMP Clone(IEnumMediaTypes** ppEnum) {
        EnumMediaTypes* e = new (std::nothrow) EnumMediaTypes(m_pos, m_map);
        if (!e) return E_OUTOFMEMORY;
        *ppEnum = e;
        return S_OK;
    }

  private:
    LONG m_ref;
    ULONG m_pos;
};

// --------------------------------------------------------------------------
HRESULT Pin::QueryInterface(REFIID riid, void** ppv) {
    if (!ppv) return E_POINTER;
    if (riid == IID_IUnknown || riid == IID_IPin) *ppv = static_cast<IPin*>(this);
    else if (riid == IID_IAMStreamConfig) *ppv = static_cast<IAMStreamConfig*>(this);
    else if (riid == IID_IKsPropertySet) *ppv = static_cast<IKsPropertySet*>(this);
    else { *ppv = nullptr; return E_NOINTERFACE; }
    AddRef();
    return S_OK;
}

HRESULT Pin::Connect(IPin* pReceivePin, const AM_MEDIA_TYPE* pmt) {
    if (!pReceivePin) return E_POINTER;
    EnterCriticalSection(&m_cs);
    if (m_connected) { LeaveCriticalSection(&m_cs); return VFW_E_ALREADY_CONNECTED; }

    Dims d = ReadDims(m_map);
    AM_MEDIA_TYPE mt;
    int bpp = pmt ? OurBitCount(pmt, m_map) : 32;
    if (pmt) {
        if (!bpp) { LeaveCriticalSection(&m_cs); return VFW_E_TYPE_NOT_ACCEPTED; }
        if (FAILED(CopyMediaType(&mt, pmt))) { LeaveCriticalSection(&m_cs); return E_OUTOFMEMORY; }
    } else if (FAILED(MakeVideoType(mt, d, bpp))) {
        LeaveCriticalSection(&m_cs);
        return E_OUTOFMEMORY;
    }

    HRESULT hr = pReceivePin->ReceiveConnection(this, &mt);
    Log("Connect hr=0x%08x", hr);
    if (FAILED(hr)) { FreeMediaType(mt); LeaveCriticalSection(&m_cs); return hr; }

    m_connected = pReceivePin;
    m_connected->AddRef();
    m_mt = mt;
    m_hasMt = true;
    m_bpp = bpp;

    hr = pReceivePin->QueryInterface(IID_IMemInputPin, (void**)&m_memIn);
    if (SUCCEEDED(hr)) hr = m_memIn->GetAllocator(&m_alloc);
    if (hr == VFW_E_NO_ALLOCATOR) {
        // Some sinks (e.g. Chrome's) expect the source to supply the allocator.
        hr = CoCreateInstance(CLSID_MemoryAllocator, nullptr, CLSCTX_INPROC_SERVER,
                              IID_IMemAllocator, (void**)&m_alloc);
        if (SUCCEEDED(hr)) {
            m_memIn->NotifyAllocator(m_alloc, FALSE);
        }
    }
    if (SUCCEEDED(hr)) {
        ALLOCATOR_PROPERTIES req = {1, (long)d.w * d.h * 4, 1, 0}, act;
        m_alloc->SetProperties(&req, &act);
        // A sink may pin its allocator's properties; commit anyway.
    }
    if (SUCCEEDED(hr)) hr = m_alloc->Commit();
    if (FAILED(hr)) Disconnect();
    LeaveCriticalSection(&m_cs);
    return hr;
}

HRESULT Pin::Disconnect() {
    EnterCriticalSection(&m_cs);
    if (m_alloc) {
        m_alloc->Decommit();
        m_alloc->Release();
        m_alloc = nullptr;
    }
    if (m_memIn) { m_memIn->Release(); m_memIn = nullptr; }
    if (m_connected) {
        m_connected->Release();
        m_connected = nullptr;
    }
    if (m_hasMt) { FreeMediaType(m_mt); m_hasMt = false; }
    LeaveCriticalSection(&m_cs);
    return S_OK;
}

HRESULT Pin::ConnectedTo(IPin** pPin) {
    if (!pPin) return E_POINTER;
    *pPin = m_connected;
    if (m_connected) m_connected->AddRef();
    return m_connected ? S_OK : VFW_E_NOT_CONNECTED;
}

HRESULT Pin::ConnectionMediaType(AM_MEDIA_TYPE* pmt) {
    if (!pmt) return E_POINTER;
    if (!m_hasMt) return VFW_E_NOT_CONNECTED;
    return CopyMediaType(pmt, &m_mt);
}

HRESULT Pin::QueryPinInfo(PIN_INFO* pInfo) {
    if (!pInfo) return E_POINTER;
    pInfo->pFilter = m_filter;
    m_filter->AddRef();
    pInfo->dir = PINDIR_OUTPUT;
    wcscpy_s(pInfo->achName, m_name);
    return S_OK;
}

HRESULT Pin::QueryId(LPWSTR* Id) {
    if (!Id) return E_POINTER;
    size_t len = wcslen(m_name) + 1;
    *Id = (LPWSTR)CoTaskMemAlloc(sizeof(wchar_t) * len);
    if (!*Id) return E_OUTOFMEMORY;
    wcscpy_s(*Id, len, m_name);
    return S_OK;
}

HRESULT Pin::EnumMediaTypes(IEnumMediaTypes** ppEnum) {
    if (!ppEnum) return E_POINTER;
    *ppEnum = new (std::nothrow) ::EnumMediaTypes(0, m_map);
    return *ppEnum ? S_OK : E_OUTOFMEMORY;
}

HRESULT Pin::SetFormat(AM_MEDIA_TYPE* pmt) {
    int bpp = OurBitCount(pmt, m_map);
    Log("SetFormat bpp=%d", bpp);
    if (!bpp) return VFW_E_UNSUPPORTED_VIDEO;
    m_bpp = bpp;
    return S_OK;
}

HRESULT Pin::GetFormat(AM_MEDIA_TYPE** ppmt) {
    if (!ppmt) return E_POINTER;
    Dims d = ReadDims(m_map);
    AM_MEDIA_TYPE* mt = (AM_MEDIA_TYPE*)CoTaskMemAlloc(sizeof(AM_MEDIA_TYPE));
    if (!mt) return E_OUTOFMEMORY;
    if (FAILED(MakeVideoType(*mt, d, 32))) { CoTaskMemFree(mt); return E_OUTOFMEMORY; }
    *ppmt = mt;
    return S_OK;
}

HRESULT Pin::GetNumberOfCapabilities(int* piCount, int* piSize) {
    if (!piCount || !piSize) return E_POINTER;
    *piCount = 2;
    *piSize = sizeof(VIDEO_STREAM_CONFIG_CAPS);
    return S_OK;
}

HRESULT Pin::GetStreamCaps(int iIndex, AM_MEDIA_TYPE** ppmt, BYTE* pSCC) {
    Log("GetStreamCaps index=%d", iIndex);
    if (!ppmt || !pSCC) return E_POINTER;
    if (iIndex < 0 || iIndex > 1) return S_FALSE;
    Dims d = ReadDims(m_map);
    AM_MEDIA_TYPE* mt = (AM_MEDIA_TYPE*)CoTaskMemAlloc(sizeof(AM_MEDIA_TYPE));
    if (!mt) return E_OUTOFMEMORY;
    if (FAILED(MakeVideoType(*mt, d, iIndex == 0 ? 32 : 24))) { CoTaskMemFree(mt); return E_OUTOFMEMORY; }
    *ppmt = mt;

    VIDEO_STREAM_CONFIG_CAPS* caps = (VIDEO_STREAM_CONFIG_CAPS*)pSCC;
    ZeroMemory(caps, sizeof(*caps));
    caps->guid = FORMAT_VideoInfo;
    caps->InputSize.cx = d.w;
    caps->InputSize.cy = d.h;
    caps->MinCroppingSize.cx = caps->MinCroppingSize.cy = 0;
    caps->MaxCroppingSize.cx = d.w;
    caps->MaxCroppingSize.cy = d.h;
    caps->CropGranularityX = caps->CropGranularityY = 1;
    caps->MinOutputSize.cx = caps->MinOutputSize.cy = 16;
    caps->MaxOutputSize.cx = d.w;
    caps->MaxOutputSize.cy = d.h;
    caps->OutputGranularityX = caps->OutputGranularityY = 1;
    caps->MinFrameInterval = caps->MaxFrameInterval = 10000000LL / d.fps;
    return S_OK;
}

void Pin::Deliver(const BYTE* topDown, int w, int h, int fps, LONGLONG index) {
    EnterCriticalSection(&m_cs);
    IMemAllocator* alloc = m_alloc;
    IMemInputPin* sink = m_memIn;
    int bpp = m_bpp;
    if (alloc) alloc->AddRef();
    if (sink) sink->AddRef();
    LeaveCriticalSection(&m_cs);

    if (alloc && sink) {
        IMediaSample* sample = nullptr;
        if (SUCCEEDED(alloc->GetBuffer(&sample, nullptr, nullptr, 0)) && sample) {
            BYTE* dst = nullptr;
            int need = w * h * (bpp / 8);
            if (SUCCEEDED(sample->GetPointer(&dst)) && sample->GetSize() >= need) {
                if (bpp == 32) {
                    for (int y = 0; y < h; ++y)
                        CopyMemory(dst + (size_t)y * w * 4, topDown + (size_t)(h - 1 - y) * w * 4,
                                   (size_t)w * 4);
                } else {
                    for (int y = 0; y < h; ++y) {
                        const BYTE* s = topDown + (size_t)(h - 1 - y) * w * 4;
                        BYTE* d = dst + (size_t)y * w * 3;
                        for (int x = 0; x < w; ++x, s += 4, d += 3) {
                            d[0] = s[0];
                            d[1] = s[1];
                            d[2] = s[2];
                        }
                    }
                }
                sample->SetActualDataLength(need);
                REFERENCE_TIME t0 = index * (10000000LL / fps);
                REFERENCE_TIME t1 = t0 + 10000000LL / fps;
                sample->SetTime(&t0, &t1);
                sample->SetSyncPoint(TRUE);
                sink->Receive(sample);
            }
            sample->Release();
        }
    }
    if (alloc) alloc->Release();
    if (sink) sink->Release();
}

// --------------------------------------------------------------------------
HRESULT Filter::QueryInterface(REFIID riid, void** ppv) {
    if (!ppv) return E_POINTER;
    if (riid == IID_IUnknown || riid == IID_IBaseFilter || riid == IID_IMediaFilter || riid == IID_IPersist)
        *ppv = static_cast<IBaseFilter*>(this);
    else if (riid == IID_IAMFilterMiscFlags) *ppv = static_cast<IAMFilterMiscFlags*>(this);
    else { *ppv = nullptr; return E_NOINTERFACE; }
    AddRef();
    return S_OK;
}

DWORD WINAPI Filter::ThreadProc(LPVOID self) {
    Filter* f = (Filter*)self;
    Dims d = ReadDims(f->m_map);
    size_t bytes = (size_t)d.w * d.h * 4;
    timeBeginPeriod(1);

    HANDLE map = OpenFileMappingA(FILE_MAP_READ, FALSE, f->m_map);
    const ShmHeader* hdr = map ? (const ShmHeader*)MapViewOfFile(map, FILE_MAP_READ, 0, 0, 0) : nullptr;
    if (hdr && (hdr->magic != SHM_MAGIC || (int)hdr->width != d.w || (int)hdr->height != d.h)) hdr = nullptr;

    BYTE* scratch = new (std::nothrow) BYTE[bytes];
    if (!scratch) return 0;
    ZeroMemory(scratch, bytes);

    LONGLONG index = 0;
    while (f->m_running) {
        if (!hdr && index % 30 == 0) {
            // The producer may have started after this graph did.
            if (map) { CloseHandle(map); map = nullptr; }
            map = OpenFileMappingA(FILE_MAP_READ, FALSE, f->m_map);
            if (map) {
                hdr = (const ShmHeader*)MapViewOfFile(map, FILE_MAP_READ, 0, 0, 0);
                if (hdr && (hdr->magic != SHM_MAGIC || (int)hdr->width != d.w ||
                            (int)hdr->height != d.h)) {
                    UnmapViewOfFile(hdr);
                    hdr = nullptr;
                }
            }
        }
        const BYTE* src = scratch;
        if (hdr) {
            const BYTE* pixels = (const BYTE*)(hdr + 1);
            for (int attempt = 0; attempt < 4; ++attempt) {
                DWORD s1 = hdr->seq;
                MemoryBarrier();
                if (s1 & 1) { Sleep(0); continue; }
                CopyMemory(scratch, pixels, bytes);
                MemoryBarrier();
                if (hdr->seq == s1) break;
            }
        }
        f->m_pin->Deliver(src, d.w, d.h, d.fps, index);
        f->m_pin2->Deliver(src, d.w, d.h, d.fps, index);
        if ((index % 90) == 0) Log("frame %lld %dx%d@%d", index, d.w, d.h, d.fps);
        ++index;
        Sleep(1000 / d.fps);
    }

    delete[] scratch;
    if (hdr) UnmapViewOfFile(hdr);
    if (map) CloseHandle(map);
    timeEndPeriod(1);
    return 0;
}

void Filter::StartThread() {
    if (m_thread) return;
    m_running = true;
    m_thread = CreateThread(nullptr, 0, ThreadProc, this, 0, nullptr);
}

void Filter::StopThread() {
    m_running = false;
    Pin* pins[2] = {m_pin, m_pin2};
    for (Pin* p : pins) {
        if (!p) continue;
        IPin* connected = nullptr;
        if (SUCCEEDED(p->ConnectedTo(&connected)) && connected) {
            IMemInputPin* sink = nullptr;
            if (SUCCEEDED(connected->QueryInterface(IID_IMemInputPin, (void**)&sink)) && sink) {
                IMemAllocator* alloc = nullptr;
                if (SUCCEEDED(sink->GetAllocator(&alloc)) && alloc) {
                    alloc->Decommit();
                    alloc->Release();
                }
                sink->Release();
            }
            connected->Release();
        }
    }
    if (m_thread) {
        WaitForSingleObject(m_thread, 2000);
        CloseHandle(m_thread);
        m_thread = nullptr;
    }
}

HRESULT Filter::Stop() {
    EnterCriticalSection(&m_cs);
    m_state = State_Stopped;
    StopThread();
    LeaveCriticalSection(&m_cs);
    return S_OK;
}

HRESULT Filter::Pause() {
    EnterCriticalSection(&m_cs);
    m_state = State_Paused;
    StartThread();
    LeaveCriticalSection(&m_cs);
    return S_OK;
}

HRESULT Filter::Run(REFERENCE_TIME) {
    EnterCriticalSection(&m_cs);
    m_state = State_Running;
    Log("Run");
    StartThread();
    LeaveCriticalSection(&m_cs);
    Log("Run in pid %lu", GetCurrentProcessId());
    return S_OK;
}

HRESULT Filter::SetSyncSource(IReferenceClock* pClock) {
    if (pClock) pClock->AddRef();
    if (m_clock) m_clock->Release();
    m_clock = pClock;
    return S_OK;
}

HRESULT Filter::GetSyncSource(IReferenceClock** ppClock) {
    if (!ppClock) return E_POINTER;
    *ppClock = m_clock;
    if (m_clock) m_clock->AddRef();
    return S_OK;
}

HRESULT Filter::EnumPins(IEnumPins** ppEnum) {
    if (!ppEnum) return E_POINTER;
    *ppEnum = new (std::nothrow) ::EnumPins(m_pin, m_pin2);
    return *ppEnum ? S_OK : E_OUTOFMEMORY;
}

HRESULT Filter::FindPin(LPCWSTR Id, IPin** ppPin) {
    if (!Id || !ppPin) return E_POINTER;
    if (wcscmp(Id, L"Preview") == 0) { *ppPin = m_pin2; m_pin2->AddRef(); return S_OK; }
    if (wcscmp(Id, L"Capture") == 0 || wcscmp(Id, L"Output") == 0) {
        *ppPin = m_pin;
        m_pin->AddRef();
        return S_OK;
    }
    *ppPin = nullptr;
    return VFW_E_NOT_FOUND;
}

HRESULT Filter::QueryFilterInfo(FILTER_INFO* pInfo) {
    if (!pInfo) return E_POINTER;
    wcscpy_s(pInfo->achName, FILTER_NAME);
    pInfo->pGraph = m_graph;
    if (m_graph) m_graph->AddRef();
    return S_OK;
}

HRESULT Filter::JoinFilterGraph(IFilterGraph* pGraph, LPCWSTR) {
    m_graph = pGraph;
    return S_OK;
}

HRESULT Filter::QueryVendorInfo(LPWSTR* pVendorInfo) {
    if (!pVendorInfo) return E_POINTER;
    const wchar_t* name = L"xtion-to-webcam";
    *pVendorInfo = (LPWSTR)CoTaskMemAlloc(sizeof(wchar_t) * (wcslen(name) + 1));
    if (!*pVendorInfo) return E_OUTOFMEMORY;
    wcscpy_s(*pVendorInfo, wcslen(name) + 1, name);
    return S_OK;
}

// --------------------------------------------------------------------------
class ClassFactory : public IClassFactory {
  public:
    ClassFactory(int index) : m_ref(1), m_index(index) { g_objects++; }
    ~ClassFactory() { g_objects--; }
    IFACEMETHODIMP QueryInterface(REFIID riid, void** ppv) {
        if (!ppv) return E_POINTER;
        if (riid == IID_IUnknown || riid == IID_IClassFactory) { *ppv = this; AddRef(); return S_OK; }
        *ppv = nullptr;
        return E_NOINTERFACE;
    }
    IFACEMETHODIMP_(ULONG) AddRef() { return InterlockedIncrement(&m_ref); }
    IFACEMETHODIMP_(ULONG) Release() {
        LONG r = InterlockedDecrement(&m_ref);
        if (r == 0) delete this;
        return r;
    }
    IFACEMETHODIMP CreateInstance(IUnknown* outer, REFIID riid, void** ppv) {
        if (outer) return CLASS_E_NOAGGREGATION;
        Filter* f = new (std::nothrow) Filter(m_index);
        if (!f) return E_OUTOFMEMORY;
        HRESULT hr = f->QueryInterface(riid, ppv);
        f->Release();
        return hr;
    }
    IFACEMETHODIMP LockServer(BOOL) { return S_OK; }

  private:
    LONG m_ref;
    int m_index;
};

STDAPI DllGetClassObject(REFCLSID rclsid, REFIID riid, LPVOID* ppv) {
    if (!ppv) return E_POINTER;
    int index = CamIndex(rclsid);
    if (index < 0) return CLASS_E_CLASSNOTAVAILABLE;
    ClassFactory* f = new (std::nothrow) ClassFactory(index);
    if (!f) return E_OUTOFMEMORY;
    HRESULT hr = f->QueryInterface(riid, ppv);
    f->Release();
    return hr;
}

STDAPI DllCanUnloadNow() {
    return g_objects == 0 ? S_OK : S_FALSE;
}

BOOL APIENTRY DllMain(HMODULE inst, DWORD reason, LPVOID) {
    if (reason == DLL_PROCESS_ATTACH) DisableThreadLibraryCalls(inst);
    return TRUE;
}
