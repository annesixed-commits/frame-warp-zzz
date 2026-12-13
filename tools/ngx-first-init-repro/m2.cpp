// m2.exe <feature dir> <out dir> [--debug] [--dlss-dir <dir>] [--extra-dir <dir>] [--app-id <n>] - 2026-12-13: m1.cpp with the GAME'S ORDER: the first NGX
// init (DLSS's) may point at another folder than Frame Warp's (the game's points at its own folder, which has no
// nvngx_latewarp.dll): step 1 of the in-game 0xBAD0000B (fw-logs\step1-*). NGX logging verbose.
// (made from m1.exe <feature dir> <out dir> [--debug], milestone M1).
// No game. Answers, on this PC:
//  A. Can plane 0 of a depth texture shaped as ZZZ tags it (DXGI 19 R32G8X24_TYPELESS, ALLOW_DEPTH_STENCIL, state
//     0xAC3 = GENERIC_READ) be copied into an R32_FLOAT texture? A1 = one CopyTextureRegion texture -> texture,
//     A2 = texture -> buffer (plane 0's footprint) -> texture. With --debug the D3D12 debug layer's messages of each
//     step are printed; the copied value is read back and compared.
//  B. Can two NGX users live on one device: DLSS through THIS exe's copy of the NGX SDK (NVSDK_NGX_D3D12_Init with
//     an app id of its own, nvngx_dlss.dll = a read-only copy of the game's in <feature dir>), created and evaluated
//     first; then Frame Warp through fw_ngx.dll (the loader's helper, its own copy of the SDK, NVIDIA's sample app
//     id), init + evaluate at the game's sizes (2560x1664 colour, 1280x832 depth = the A copy); then DLSS evaluated
//     again. Every NGX result code is printed.
//  C. The identity warp's output against its input, per pixel (bit-exact count), and the GPU time of one warp
//     (timestamps; only meaningful on a quiet GPU).
// Output: <out dir>\result.txt. fw_ngx.dll is loaded from the folder of this exe's parent (fw-build).
#include <windows.h>
#include <d3d12.h>
#include <dxgi1_6.h>
#include <cstdio>
#include <cstdarg>
#include <cstring>
#include <cmath>
#include <string>
#include <vector>
#include <nvsdk_ngx.h>
#include <nvsdk_ngx_helpers.h>
#include "fw_ngx.h"
#include <algorithm>

#pragma comment(lib, "d3d12.lib")
#pragma comment(lib, "dxgi.lib")
#pragma comment(lib, "dxguid.lib")

static FILE *out_file;
static void say(const char *fmt, ...)
{
	char line[2048];
	va_list a; va_start(a, fmt); vsnprintf(line, sizeof(line), fmt, a); va_end(a);
	printf("%s\n", line); fflush(stdout);
	if (out_file) { fprintf(out_file, "%s\n", line); fflush(out_file); }
}

static ID3D12Device *dev;
static ID3D12CommandQueue *queue;
static ID3D12CommandAllocator *alloc;
static ID3D12GraphicsCommandList *list;
static ID3D12Fence *fence;
static UINT64 fence_value;
static HANDLE event;
static ID3D12InfoQueue *info;

static void drain(const char *step)
{
	if (!info) return;
	UINT64 n = info->GetNumStoredMessages();
	unsigned errors = 0, warnings = 0;
	for (UINT64 i = 0; i < n; i++) {
		SIZE_T size = 0;
		info->GetMessage(i, NULL, &size);
		std::vector<char> buf(size);
		D3D12_MESSAGE *m = (D3D12_MESSAGE*)buf.data();
		info->GetMessage(i, m, &size);
		if (m->Severity <= D3D12_MESSAGE_SEVERITY_ERROR) errors++;
		else if (m->Severity == D3D12_MESSAGE_SEVERITY_WARNING) warnings++;
		else continue;
		say("  [debug layer, %s] %s: %s", step, m->Severity <= D3D12_MESSAGE_SEVERITY_ERROR ? "ERROR" : "warning", m->pDescription);
	}
	info->ClearStoredMessages();
	say("  [debug layer] %s: %u errors, %u warnings", step, errors, warnings);
}

static void begin() { alloc->Reset(); list->Reset(alloc, NULL); }
static HRESULT submit()
{
	HRESULT hr = list->Close();
	if (FAILED(hr)) { say("  list Close failed 0x%08X", (unsigned)hr); return hr; }
	ID3D12CommandList *l[] = { list };
	queue->ExecuteCommandLists(1, l);
	queue->Signal(fence, ++fence_value);
	if (fence->GetCompletedValue() < fence_value) { fence->SetEventOnCompletion(fence_value, event); WaitForSingleObject(event, 30000); }
	hr = dev->GetDeviceRemovedReason();
	if (FAILED(hr)) say("  DEVICE REMOVED 0x%08X", (unsigned)hr);
	return hr;
}

static ID3D12Resource *buffer(UINT64 size, D3D12_HEAP_TYPE type, D3D12_RESOURCE_STATES state)
{
	D3D12_HEAP_PROPERTIES hp = {}; hp.Type = type;
	D3D12_RESOURCE_DESC rd = {}; rd.Dimension = D3D12_RESOURCE_DIMENSION_BUFFER; rd.Width = size; rd.Height = 1;
	rd.DepthOrArraySize = 1; rd.MipLevels = 1; rd.SampleDesc.Count = 1; rd.Layout = D3D12_TEXTURE_LAYOUT_ROW_MAJOR;
	ID3D12Resource *r = NULL;
	dev->CreateCommittedResource(&hp, D3D12_HEAP_FLAG_NONE, &rd, state, NULL, IID_PPV_ARGS(&r));
	return r;
}

static ID3D12Resource *texture(UINT w, UINT h, DXGI_FORMAT f, D3D12_RESOURCE_FLAGS flags, D3D12_RESOURCE_STATES state,
	const D3D12_CLEAR_VALUE *clear = NULL)
{
	D3D12_HEAP_PROPERTIES hp = {}; hp.Type = D3D12_HEAP_TYPE_DEFAULT;
	D3D12_RESOURCE_DESC rd = {}; rd.Dimension = D3D12_RESOURCE_DIMENSION_TEXTURE2D; rd.Width = w; rd.Height = h;
	rd.DepthOrArraySize = 1; rd.MipLevels = 1; rd.Format = f; rd.SampleDesc.Count = 1; rd.Flags = flags;
	ID3D12Resource *r = NULL;
	HRESULT hr = dev->CreateCommittedResource(&hp, D3D12_HEAP_FLAG_NONE, &rd, state, clear, IID_PPV_ARGS(&r));
	if (FAILED(hr)) say("  CreateCommittedResource %ux%u format %d failed 0x%08X", w, h, (int)f, (unsigned)hr);
	return r;
}

static void barrier(ID3D12Resource *r, D3D12_RESOURCE_STATES a, D3D12_RESOURCE_STATES b)
{
	D3D12_RESOURCE_BARRIER br = {}; br.Type = D3D12_RESOURCE_BARRIER_TYPE_TRANSITION;
	br.Transition.pResource = r; br.Transition.StateBefore = a; br.Transition.StateAfter = b;
	br.Transition.Subresource = D3D12_RESOURCE_BARRIER_ALL_SUBRESOURCES;
	list->ResourceBarrier(1, &br);
}

// Reads subresource 0 of a texture (in COPY_SOURCE) back; returns the bytes of row y, x as floats / bytes
static std::vector<BYTE> read_back(ID3D12Resource *tex, D3D12_PLACED_SUBRESOURCE_FOOTPRINT *fp_out)
{
	D3D12_RESOURCE_DESC d = tex->GetDesc();
	D3D12_PLACED_SUBRESOURCE_FOOTPRINT fp; UINT64 bytes;
	dev->GetCopyableFootprints(&d, 0, 1, 0, &fp, NULL, NULL, &bytes);
	ID3D12Resource *rb = buffer(bytes, D3D12_HEAP_TYPE_READBACK, D3D12_RESOURCE_STATE_COPY_DEST);
	begin();
	D3D12_TEXTURE_COPY_LOCATION dst = {}, src = {};
	dst.pResource = rb; dst.Type = D3D12_TEXTURE_COPY_TYPE_PLACED_FOOTPRINT; dst.PlacedFootprint = fp;
	src.pResource = tex; src.Type = D3D12_TEXTURE_COPY_TYPE_SUBRESOURCE_INDEX; src.SubresourceIndex = 0;
	list->CopyTextureRegion(&dst, 0, 0, 0, &src, NULL);
	submit();
	std::vector<BYTE> data((size_t)bytes);
	void *m; D3D12_RANGE r = { 0, (SIZE_T)bytes };
	if (SUCCEEDED(rb->Map(0, &r, &m))) { memcpy(data.data(), m, (size_t)bytes); D3D12_RANGE nw = { 0, 0 }; rb->Unmap(0, &nw); }
	rb->Release();
	*fp_out = fp;
	return data;
}

static void upload(ID3D12Resource *tex, const std::vector<BYTE> &rows, UINT row_bytes)
{
	D3D12_RESOURCE_DESC d = tex->GetDesc();
	D3D12_PLACED_SUBRESOURCE_FOOTPRINT fp; UINT64 bytes;
	dev->GetCopyableFootprints(&d, 0, 1, 0, &fp, NULL, NULL, &bytes);
	ID3D12Resource *up = buffer(bytes, D3D12_HEAP_TYPE_UPLOAD, D3D12_RESOURCE_STATE_GENERIC_READ);
	BYTE *m; D3D12_RANGE nr = { 0, 0 };
	up->Map(0, &nr, (void**)&m);
	for (UINT y = 0; y < d.Height; y++) memcpy(m + fp.Offset + (size_t)y * fp.Footprint.RowPitch, &rows[(size_t)y * row_bytes], row_bytes);
	up->Unmap(0, NULL);
	begin();
	D3D12_TEXTURE_COPY_LOCATION dst = {}, src = {};
	dst.pResource = tex; dst.Type = D3D12_TEXTURE_COPY_TYPE_SUBRESOURCE_INDEX;
	src.pResource = up; src.Type = D3D12_TEXTURE_COPY_TYPE_PLACED_FOOTPRINT; src.PlacedFootprint = fp;
	list->CopyTextureRegion(&dst, 0, 0, 0, &src, NULL);
	submit();
	up->Release();
}

static const UINT BW = 2560, BH = 1664, DW = 1280, DH = 832;
static const float DEPTH_VALUE = 0.25f;

int wmain(int argc, wchar_t **argv)
{
	if (argc < 3) { printf("usage: m1.exe <feature dir> <out dir> [--debug]\n"); return 2; }
	std::wstring feature = argv[1], outdir = argv[2];
	bool debug = false;
	std::wstring dlss_dir = feature;
	std::wstring extra_dir;
	unsigned long long app_id = 0x5A5A0001ull;
	for (int a = 3; a < argc; a++) {
		if (!wcscmp(argv[a], L"--debug")) debug = true;
		else if (!wcscmp(argv[a], L"--dlss-dir") && a + 1 < argc) dlss_dir = argv[++a];
		else if (!wcscmp(argv[a], L"--extra-dir") && a + 1 < argc) extra_dir = argv[++a];
		else if (!wcscmp(argv[a], L"--app-id") && a + 1 < argc) app_id = wcstoull(argv[++a], nullptr, 0);
	}
	CreateDirectoryW(outdir.c_str(), NULL);
	out_file = _wfopen((outdir + L"\\result.txt").c_str(), L"w");
	say("m1 (fw1 milestone M1), debug layer %s", debug ? "ON" : "off");

	if (debug) {
		ID3D12Debug *d = NULL;
		if (SUCCEEDED(D3D12GetDebugInterface(IID_PPV_ARGS(&d)))) { d->EnableDebugLayer(); d->Release(); }
		else say("debug layer not available");
	}
	IDXGIFactory6 *factory = NULL; IDXGIAdapter1 *adapter = NULL;
	CreateDXGIFactory1(IID_PPV_ARGS(&factory));
	for (UINT i = 0; factory->EnumAdapterByGpuPreference(i, DXGI_GPU_PREFERENCE_HIGH_PERFORMANCE, IID_PPV_ARGS(&adapter)) == S_OK; i++) {
		DXGI_ADAPTER_DESC1 d; adapter->GetDesc1(&d);
		if (d.VendorId == 0x10DE && !(d.Flags & DXGI_ADAPTER_FLAG_SOFTWARE)) break;
		adapter->Release(); adapter = NULL;
	}
	if (!adapter || FAILED(D3D12CreateDevice(adapter, D3D_FEATURE_LEVEL_12_0, IID_PPV_ARGS(&dev)))) { say("no NVIDIA device"); return 1; }
	if (debug) dev->QueryInterface(IID_PPV_ARGS(&info));
	D3D12_COMMAND_QUEUE_DESC qd = {}; qd.Type = D3D12_COMMAND_LIST_TYPE_DIRECT;
	dev->CreateCommandQueue(&qd, IID_PPV_ARGS(&queue));
	dev->CreateCommandAllocator(D3D12_COMMAND_LIST_TYPE_DIRECT, IID_PPV_ARGS(&alloc));
	dev->CreateCommandList(0, D3D12_COMMAND_LIST_TYPE_DIRECT, alloc, NULL, IID_PPV_ARGS(&list));
	list->Close();
	dev->CreateFence(0, D3D12_FENCE_FLAG_NONE, IID_PPV_ARGS(&fence));
	event = CreateEventW(NULL, FALSE, FALSE, NULL);
	drain("device");

	// ---- A: the depth copy --------------------------------------------------------------------------------------
	say("A. depth plane 0 of DXGI 19 (ALLOW_DEPTH_STENCIL, state 0xAC3) -> R32_FLOAT, %ux%u, cleared to %.2f", DW, DH, DEPTH_VALUE);
	D3D12_CLEAR_VALUE cv = {}; cv.Format = DXGI_FORMAT_D32_FLOAT_S8X24_UINT;
	ID3D12Resource *game_depth = texture(DW, DH, DXGI_FORMAT_R32G8X24_TYPELESS, D3D12_RESOURCE_FLAG_ALLOW_DEPTH_STENCIL,
		D3D12_RESOURCE_STATE_DEPTH_WRITE, &cv);
	ID3D12DescriptorHeap *dsv_heap = NULL;
	D3D12_DESCRIPTOR_HEAP_DESC hd = {}; hd.Type = D3D12_DESCRIPTOR_HEAP_TYPE_DSV; hd.NumDescriptors = 1;
	dev->CreateDescriptorHeap(&hd, IID_PPV_ARGS(&dsv_heap));
	D3D12_DEPTH_STENCIL_VIEW_DESC dsv = {}; dsv.Format = DXGI_FORMAT_D32_FLOAT_S8X24_UINT; dsv.ViewDimension = D3D12_DSV_DIMENSION_TEXTURE2D;
	dev->CreateDepthStencilView(game_depth, &dsv, dsv_heap->GetCPUDescriptorHandleForHeapStart());
	begin();
	list->ClearDepthStencilView(dsv_heap->GetCPUDescriptorHandleForHeapStart(), D3D12_CLEAR_FLAG_DEPTH | D3D12_CLEAR_FLAG_STENCIL, DEPTH_VALUE, 7, 0, NULL);
	barrier(game_depth, D3D12_RESOURCE_STATE_DEPTH_WRITE, D3D12_RESOURCE_STATE_GENERIC_READ);
	submit();
	drain("clear + DEPTH_WRITE -> GENERIC_READ (0xAC3)");

	// A1: direct
	ID3D12Resource *copy1 = texture(DW, DH, DXGI_FORMAT_R32_FLOAT, D3D12_RESOURCE_FLAG_NONE, D3D12_RESOURCE_STATE_COPY_DEST);
	begin();
	{
		D3D12_TEXTURE_COPY_LOCATION dst = {}, src = {};
		dst.pResource = copy1; dst.Type = D3D12_TEXTURE_COPY_TYPE_SUBRESOURCE_INDEX; dst.SubresourceIndex = 0;
		src.pResource = game_depth; src.Type = D3D12_TEXTURE_COPY_TYPE_SUBRESOURCE_INDEX; src.SubresourceIndex = 0;
		list->CopyTextureRegion(&dst, 0, 0, 0, &src, NULL);
	}
	barrier(copy1, D3D12_RESOURCE_STATE_COPY_DEST, D3D12_RESOURCE_STATE_COPY_SOURCE);
	HRESULT a1 = submit();
	drain("A1 CopyTextureRegion depth plane 0 -> R32_FLOAT texture");
	D3D12_PLACED_SUBRESOURCE_FOOTPRINT fp;
	std::vector<BYTE> back = read_back(copy1, &fp);
	float v1 = *(float*)(back.data() + fp.Offset + (size_t)(DH / 2) * fp.Footprint.RowPitch + (DW / 2) * 4);
	say("A1 direct copy: submit 0x%08X, value read back %.6f (want %.6f) -> %s", (unsigned)a1, v1, DEPTH_VALUE, v1 == DEPTH_VALUE ? "SAME" : "DIFFERENT");

	// A2: through a buffer
	D3D12_RESOURCE_DESC dd = game_depth->GetDesc();
	D3D12_PLACED_SUBRESOURCE_FOOTPRINT pfp; UINT64 pbytes;
	dev->GetCopyableFootprints(&dd, 0, 1, 0, &pfp, NULL, NULL, &pbytes);
	say("A2 plane 0 footprint: format %d, %ux%u, row pitch %u, %llu bytes", (int)pfp.Footprint.Format, pfp.Footprint.Width,
		pfp.Footprint.Height, pfp.Footprint.RowPitch, pbytes);
	ID3D12Resource *mid = buffer(pbytes, D3D12_HEAP_TYPE_DEFAULT, D3D12_RESOURCE_STATE_COPY_DEST);
	ID3D12Resource *copy2 = texture(DW, DH, DXGI_FORMAT_R32_FLOAT, D3D12_RESOURCE_FLAG_NONE, D3D12_RESOURCE_STATE_COPY_DEST);
	begin();
	{
		D3D12_TEXTURE_COPY_LOCATION dst = {}, src = {};
		dst.pResource = mid; dst.Type = D3D12_TEXTURE_COPY_TYPE_PLACED_FOOTPRINT; dst.PlacedFootprint = pfp;
		src.pResource = game_depth; src.Type = D3D12_TEXTURE_COPY_TYPE_SUBRESOURCE_INDEX; src.SubresourceIndex = 0;
		list->CopyTextureRegion(&dst, 0, 0, 0, &src, NULL);
		barrier(mid, D3D12_RESOURCE_STATE_COPY_DEST, D3D12_RESOURCE_STATE_COPY_SOURCE);
		D3D12_PLACED_SUBRESOURCE_FOOTPRINT f2 = pfp; f2.Footprint.Format = DXGI_FORMAT_R32_FLOAT;
		D3D12_TEXTURE_COPY_LOCATION dst2 = {}, src2 = {};
		dst2.pResource = copy2; dst2.Type = D3D12_TEXTURE_COPY_TYPE_SUBRESOURCE_INDEX;
		src2.pResource = mid; src2.Type = D3D12_TEXTURE_COPY_TYPE_PLACED_FOOTPRINT; src2.PlacedFootprint = f2;
		list->CopyTextureRegion(&dst2, 0, 0, 0, &src2, NULL);
	}
	barrier(copy2, D3D12_RESOURCE_STATE_COPY_DEST, D3D12_RESOURCE_STATE_COPY_SOURCE);
	HRESULT a2 = submit();
	drain("A2 depth plane 0 -> buffer -> R32_FLOAT texture");
	back = read_back(copy2, &fp);
	float v2 = *(float*)(back.data() + fp.Offset + (size_t)(DH / 2) * fp.Footprint.RowPitch + (DW / 2) * 4);
	say("A2 through a buffer: submit 0x%08X, value read back %.6f (want %.6f) -> %s", (unsigned)a2, v2, DEPTH_VALUE, v2 == DEPTH_VALUE ? "SAME" : "DIFFERENT");

	// The depth NGX reads below: copy1 (or copy2), in NON_PIXEL_SHADER_RESOURCE
	ID3D12Resource *depth = copy1;
	begin();
	barrier(copy1, D3D12_RESOURCE_STATE_COPY_SOURCE, D3D12_RESOURCE_STATE_NON_PIXEL_SHADER_RESOURCE);
	barrier(copy2, D3D12_RESOURCE_STATE_COPY_SOURCE, D3D12_RESOURCE_STATE_NON_PIXEL_SHADER_RESOURCE);
	submit();
	drain("depth copies -> NON_PIXEL_SHADER_RESOURCE");

	// ---- B: DLSS first, through this exe's NGX ---------------------------------------------------------------------
	say("B. two NGX users on one device");
	ID3D12Resource *lo_colour = texture(DW, DH, DXGI_FORMAT_R8G8B8A8_UNORM, D3D12_RESOURCE_FLAG_NONE, D3D12_RESOURCE_STATE_COPY_DEST);
	ID3D12Resource *mv = texture(DW, DH, DXGI_FORMAT_R16G16_FLOAT, D3D12_RESOURCE_FLAG_NONE, D3D12_RESOURCE_STATE_COPY_DEST);
	ID3D12Resource *dlss_out = texture(BW, BH, DXGI_FORMAT_R8G8B8A8_UNORM, D3D12_RESOURCE_FLAG_ALLOW_UNORDERED_ACCESS, D3D12_RESOURCE_STATE_UNORDERED_ACCESS);
	std::vector<BYTE> lo((size_t)DW * DH * 4);
	for (UINT y = 0; y < DH; y++) for (UINT x = 0; x < DW; x++) { BYTE *p = &lo[((size_t)y * DW + x) * 4]; p[0] = (BYTE)(x / 5); p[1] = (BYTE)(y / 4); p[2] = 90; p[3] = 255; }
	upload(lo_colour, lo, DW * 4);
	std::vector<BYTE> zero((size_t)DW * DH * 4, 0);
	upload(mv, zero, DW * 4);
	begin();
	barrier(lo_colour, D3D12_RESOURCE_STATE_COPY_DEST, D3D12_RESOURCE_STATE_NON_PIXEL_SHADER_RESOURCE);
	barrier(mv, D3D12_RESOURCE_STATE_COPY_DEST, D3D12_RESOURCE_STATE_NON_PIXEL_SHADER_RESOURCE);
	submit();

	std::wstring dlss_log = outdir + L"\\ngx-log-dlss";
	CreateDirectoryW(dlss_log.c_str(), NULL);
	// --extra-dir = the fix under test: a second folder in the FIRST init's list (what an slInit hook would add)
	const wchar_t *paths[] = { dlss_dir.c_str(), extra_dir.c_str() };
	NVSDK_NGX_FeatureCommonInfo common = {};
	common.PathListInfo.Path = paths; common.PathListInfo.Length = extra_dir.empty() ? 1 : 2;
	common.LoggingInfo.MinimumLoggingLevel = NVSDK_NGX_LOGGING_LEVEL_VERBOSE;
	const unsigned long long dlss_app = app_id;
	NVSDK_NGX_Result r = NVSDK_NGX_D3D12_Init(dlss_app, dlss_log.c_str(), dev, &common, NVSDK_NGX_Version_API);
	say("B1 DLSS side: NVSDK_NGX_D3D12_Init (app id 0x%llX) = 0x%08X", dlss_app, (unsigned)r);
	NVSDK_NGX_Parameter *caps = NULL;
	NVSDK_NGX_Handle *dlss = NULL;
	bool dlss_ok = false;
	if (NVSDK_NGX_SUCCEED(r)) {
		r = NVSDK_NGX_D3D12_GetCapabilityParameters(&caps);
		int available = -1;
		if (caps) caps->Get(NVSDK_NGX_Parameter_SuperSampling_Available, &available);
		say("B2 DLSS side: GetCapabilityParameters = 0x%08X, SuperSampling.Available = %d", (unsigned)r, available);
		NVSDK_NGX_DLSS_Create_Params cp = {};
		cp.Feature.InWidth = DW; cp.Feature.InHeight = DH; cp.Feature.InTargetWidth = BW; cp.Feature.InTargetHeight = BH;
		cp.Feature.InPerfQualityValue = NVSDK_NGX_PerfQuality_Value_MaxPerf;
		cp.InFeatureCreateFlags = NVSDK_NGX_DLSS_Feature_Flags_MVLowRes | NVSDK_NGX_DLSS_Feature_Flags_DepthInverted;
		begin();
		r = caps ? NGX_D3D12_CREATE_DLSS_EXT(list, 1, 1, &dlss, caps, &cp) : NVSDK_NGX_Result_Fail;
		submit();
		say("B3 DLSS side: create DLSS %ux%u -> %ux%u = 0x%08X", DW, DH, BW, BH, (unsigned)r);
		if (NVSDK_NGX_SUCCEED(r)) {
			NVSDK_NGX_D3D12_DLSS_Eval_Params ep = {};
			ep.Feature.pInColor = lo_colour; ep.Feature.pInOutput = dlss_out; ep.pInDepth = depth; ep.pInMotionVectors = mv;
			ep.InRenderSubrectDimensions.Width = DW; ep.InRenderSubrectDimensions.Height = DH;
			begin();
			r = NGX_D3D12_EVALUATE_DLSS_EXT(list, dlss, caps, &ep);
			HRESULT hr = submit();
			say("B4 DLSS side: evaluate = 0x%08X (submit 0x%08X)", (unsigned)r, (unsigned)hr);
			dlss_ok = NVSDK_NGX_SUCCEED(r) && SUCCEEDED(hr);
		}
	}
	drain("B DLSS create + evaluate");

	// ---- Frame Warp through the loader's helper DLL ----------------------------------------------------------------
	wchar_t self[MAX_PATH]; GetModuleFileNameW(NULL, self, MAX_PATH);
	*wcsrchr(self, L'\\') = 0; *wcsrchr(self, L'\\') = 0;
	std::wstring helper = std::wstring(self) + L"\\fw_ngx.dll";
	HMODULE h = LoadLibraryExW(helper.c_str(), NULL, LOAD_WITH_ALTERED_SEARCH_PATH);
	if (!h) { say("could not load %ls (%lu)", helper.c_str(), GetLastError()); return 1; }
	FwNgxInit *fw_init = (FwNgxInit*)GetProcAddress(h, "fw_ngx_init");
	FwNgxEvaluate *fw_eval = (FwNgxEvaluate*)GetProcAddress(h, "fw_ngx_evaluate");
	FwNgxSetLog *fw_log = (FwNgxSetLog*)GetProcAddress(h, "fw_ngx_set_log");
	fw_log([](const char *line) { say("  [fw_ngx] %s", line); });
	uint32_t code = 0; char status[256] = "";
	std::wstring lw_log = outdir + L"\\ngx-log-latewarp";
	int ok = fw_init(dev, feature.c_str(), lw_log.c_str(), &code, status, sizeof(status));
	say("B5 Frame Warp side (fw_ngx.dll, sample app id): init = %d, NGX 0x%08X, \"%s\"", ok, code, status);

	ID3D12Resource *colour = texture(BW, BH, DXGI_FORMAT_R8G8B8A8_UNORM, D3D12_RESOURCE_FLAG_NONE, D3D12_RESOURCE_STATE_COPY_DEST);
	ID3D12Resource *warped = texture(BW, BH, DXGI_FORMAT_R8G8B8A8_UNORM, D3D12_RESOURCE_FLAG_ALLOW_UNORDERED_ACCESS, D3D12_RESOURCE_STATE_UNORDERED_ACCESS);
	std::vector<BYTE> pic((size_t)BW * BH * 4);
	for (UINT y = 0; y < BH; y++) for (UINT x = 0; x < BW; x++) {
		BYTE *p = &pic[((size_t)y * BW + x) * 4];
		p[0] = (BYTE)((x * 7) ^ (y * 3)); p[1] = (BYTE)(x / 11 + y / 7); p[2] = (BYTE)((x / 64 + y / 64) % 2 ? 220 : 30); p[3] = 255;
	}
	upload(colour, pic, BW * 4);
	begin(); barrier(colour, D3D12_RESOURCE_STATE_COPY_DEST, D3D12_RESOURCE_STATE_NON_PIXEL_SHADER_RESOURCE); submit();

	// The game's projection (constants.csv row, row-vector) and an arbitrary camera; identity = target == rendered
	float proj[16] = { 1.54545593f, 0, 0, 0, 0, 2.37762451f, 0, 0, 0, 0, 5.96046448e-06f, -1, 0, 0, 0.0300001781f, 0 };
	float view[16] = { 1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1, 0, -2, -5, 3, 1 };
	FwNgxInputs in = {};
	in.colour = colour; in.depth = depth; in.output = warped; in.width = BW; in.height = BH; in.depth_width = DW; in.depth_height = DH;
	in.depth_inverted = 1; in.rendered_world_to_view = view; in.rendered_view_to_clip = proj; in.target_world_to_view = view;
	in.target_view_to_clip = proj;
	ID3D12QueryHeap *qh = NULL;
	D3D12_QUERY_HEAP_DESC qhd = {}; qhd.Type = D3D12_QUERY_HEAP_TYPE_TIMESTAMP; qhd.Count = 64;
	dev->CreateQueryHeap(&qhd, IID_PPV_ARGS(&qh));
	ID3D12Resource *qrb = buffer(64 * 8, D3D12_HEAP_TYPE_READBACK, D3D12_RESOURCE_STATE_COPY_DEST);
	bool warp_ok = false;
	if (ok) {
		begin();
		ok = fw_eval(list, &in, &code, status, sizeof(status));
		HRESULT hr = submit();
		say("B6 Frame Warp side: evaluate (identity, %ux%u colour, %ux%u depth) = %d, NGX 0x%08X, \"%s\" (submit 0x%08X)", BW, BH, DW, DH,
			ok, code, status, (unsigned)hr);
		warp_ok = ok && SUCCEEDED(hr);
		drain("B Frame Warp init + evaluate");
		// C: identity per pixel
		begin(); barrier(warped, D3D12_RESOURCE_STATE_UNORDERED_ACCESS, D3D12_RESOURCE_STATE_COPY_SOURCE); submit();
		back = read_back(warped, &fp);
		begin(); barrier(warped, D3D12_RESOURCE_STATE_COPY_SOURCE, D3D12_RESOURCE_STATE_UNORDERED_ACCESS); submit();
		size_t exact = 0, max_diff = 0, over1 = 0;
		for (UINT y = 0; y < BH; y++) for (UINT x = 0; x < BW; x++) {
			const BYTE *a = back.data() + fp.Offset + (size_t)y * fp.Footprint.RowPitch + x * 4, *b = &pic[((size_t)y * BW + x) * 4];
			size_t d = 0;
			for (int c = 0; c < 3; c++) d = max(d, (size_t)abs((int)a[c] - (int)b[c]));
			exact += d == 0; over1 += d > 1; max_diff = max(max_diff, d);
		}
		say("C1 identity warp at %ux%u: %zu of %u pixels bit-exact, %zu differ by more than 1/255, largest difference %zu/255",
			BW, BH, exact, BW * BH, over1, max_diff);
		// C2: GPU time of one warp, 30 times
		begin();
		for (UINT i = 0; i < 30; i++) {
			list->EndQuery(qh, D3D12_QUERY_TYPE_TIMESTAMP, 2 * i);
			fw_eval(list, &in, &code, status, sizeof(status));
			list->EndQuery(qh, D3D12_QUERY_TYPE_TIMESTAMP, 2 * i + 1);
		}
		list->ResolveQueryData(qh, D3D12_QUERY_TYPE_TIMESTAMP, 0, 60, qrb, 0);
		submit();
		UINT64 freq = 0; queue->GetTimestampFrequency(&freq);
		UINT64 *t; D3D12_RANGE rr = { 0, 60 * 8 };
		std::vector<double> ms;
		if (SUCCEEDED(qrb->Map(0, &rr, (void**)&t))) {
			for (UINT i = 0; i < 30; i++) ms.push_back((double)(t[2 * i + 1] - t[2 * i]) * 1000.0 / freq);
			D3D12_RANGE nw = { 0, 0 }; qrb->Unmap(0, &nw);
		}
		std::sort(ms.begin(), ms.end());
		if (!ms.empty())
			say("C2 GPU time of one warp at %ux%u (30 in one list, timestamps): median %.3f ms, min %.3f, max %.3f", BW, BH,
				ms[ms.size() / 2], ms.front(), ms.back());
		drain("C");
	}

	// ---- DLSS again, after Frame Warp ------------------------------------------------------------------------------
	if (dlss) {
		NVSDK_NGX_D3D12_DLSS_Eval_Params ep = {};
		ep.Feature.pInColor = lo_colour; ep.Feature.pInOutput = dlss_out; ep.pInDepth = depth; ep.pInMotionVectors = mv;
		ep.InRenderSubrectDimensions.Width = DW; ep.InRenderSubrectDimensions.Height = DH;
		begin();
		r = NGX_D3D12_EVALUATE_DLSS_EXT(list, dlss, caps, &ep);
		HRESULT hr = submit();
		say("B7 DLSS side again, after Frame Warp: evaluate = 0x%08X (submit 0x%08X)", (unsigned)r, (unsigned)hr);
		dlss_ok = dlss_ok && NVSDK_NGX_SUCCEED(r) && SUCCEEDED(hr);
		// And Frame Warp once more after that
		if (warp_ok) {
			begin();
			ok = fw_eval(list, &in, &code, status, sizeof(status));
			hr = submit();
			say("B8 Frame Warp again after DLSS: evaluate = %d, NGX 0x%08X (submit 0x%08X)", ok, code, (unsigned)hr);
			warp_ok = ok && SUCCEEDED(hr);
		}
		drain("B7/B8");
	}
	say("VERDICT M1: depth copy direct %s, through a buffer %s; DLSS %s; Frame Warp %s; both on one device %s",
		v1 == DEPTH_VALUE && SUCCEEDED(a1) ? "OK" : "FAILED", v2 == DEPTH_VALUE && SUCCEEDED(a2) ? "OK" : "FAILED",
		dlss_ok ? "OK" : "FAILED", warp_ok ? "OK" : "FAILED", dlss_ok && warp_ok ? "YES" : "NOT SHOWN");
	// No NGX shutdown on purpose (the loader never calls it either); the process ends
	fclose(out_file);
	return 0;
}
