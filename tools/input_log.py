# input_log.py <out folder> [seconds] - 2026-12-13 (README.md stage A).
# One job: log the camera input (mouse movement + XInput pads) with the same clock the fwprobe uses (QPC in
# microseconds = its qpc_us), so the capture's camera rows can be set against what the hand did.
# It runs in ITS OWN PROCESS, outside the game: a message-only window registered as a raw-input sink for the mouse
# (RIDEV_INPUTSINK: it gets a copy of the mouse data, the game's own raw input is not touched), and XInputGetState
# polled about 250 times a second. It opens no other process, hooks nothing, and logs NO keyboard.
# Files: info.txt, mouse.csv (one row per raw mouse packet), pad.csv (one row per changed pad state). Flushed once
# a second, so a killed run leaves readable files. Ends after [seconds] (default 1800) or when killed.
# The stamp is taken when the packet is read here, not when the device sent it (a fraction of a ms later).
import ctypes, ctypes.wintypes as wt, os, sys, threading, time

user32 = ctypes.WinDLL('user32', use_last_error=True)
kernel32 = ctypes.WinDLL('kernel32', use_last_error=True)
LRESULT = ctypes.c_ssize_t
WNDPROC = ctypes.WINFUNCTYPE(LRESULT, wt.HWND, wt.UINT, wt.WPARAM, wt.LPARAM)


class WNDCLASSW(ctypes.Structure):
    _fields_ = [('style', wt.UINT), ('lpfnWndProc', WNDPROC), ('cbClsExtra', ctypes.c_int), ('cbWndExtra', ctypes.c_int),
                ('hInstance', wt.HANDLE), ('hIcon', wt.HANDLE), ('hCursor', wt.HANDLE), ('hbrBackground', wt.HANDLE),
                ('lpszMenuName', wt.LPCWSTR), ('lpszClassName', wt.LPCWSTR)]


class RAWINPUTDEVICE(ctypes.Structure):
    _fields_ = [('usUsagePage', wt.USHORT), ('usUsage', wt.USHORT), ('dwFlags', wt.DWORD), ('hwndTarget', wt.HWND)]


class RAWINPUTHEADER(ctypes.Structure):
    _fields_ = [('dwType', wt.DWORD), ('dwSize', wt.DWORD), ('hDevice', wt.HANDLE), ('wParam', wt.WPARAM)]


class RAWMOUSE(ctypes.Structure):
    _fields_ = [('usFlags', wt.USHORT), ('_pad', wt.USHORT), ('usButtonFlags', wt.USHORT), ('usButtonData', wt.USHORT),
                ('ulRawButtons', wt.ULONG), ('lLastX', wt.LONG), ('lLastY', wt.LONG), ('ulExtraInformation', wt.ULONG)]


class RAWINPUT(ctypes.Structure):
    _fields_ = [('header', RAWINPUTHEADER), ('mouse', RAWMOUSE)]


class XINPUT_GAMEPAD(ctypes.Structure):
    _fields_ = [('wButtons', wt.WORD), ('bLeftTrigger', ctypes.c_ubyte), ('bRightTrigger', ctypes.c_ubyte),
                ('sThumbLX', wt.SHORT), ('sThumbLY', wt.SHORT), ('sThumbRX', wt.SHORT), ('sThumbRY', wt.SHORT)]


class XINPUT_STATE(ctypes.Structure):
    _fields_ = [('dwPacketNumber', wt.DWORD), ('Gamepad', XINPUT_GAMEPAD)]


user32.DefWindowProcW.argtypes = [wt.HWND, wt.UINT, wt.WPARAM, wt.LPARAM]
user32.DefWindowProcW.restype = LRESULT
user32.CreateWindowExW.argtypes = [wt.DWORD, wt.LPCWSTR, wt.LPCWSTR, wt.DWORD, ctypes.c_int, ctypes.c_int, ctypes.c_int,
                                   ctypes.c_int, wt.HWND, wt.HANDLE, wt.HANDLE, wt.LPVOID]
user32.CreateWindowExW.restype = wt.HWND
user32.GetRawInputData.argtypes = [wt.HANDLE, wt.UINT, wt.LPVOID, ctypes.POINTER(wt.UINT), wt.UINT]
user32.GetRawInputData.restype = wt.UINT
user32.SetTimer.argtypes = [wt.HWND, ctypes.c_size_t, wt.UINT, wt.LPVOID]
user32.GetMessageW.argtypes = [ctypes.POINTER(wt.MSG), wt.HWND, wt.UINT, wt.UINT]
user32.DispatchMessageW.argtypes = [ctypes.POINTER(wt.MSG)]
kernel32.GetModuleHandleW.restype = wt.HANDLE
kernel32.GetModuleHandleW.argtypes = [wt.LPCWSTR]

WM_INPUT, WM_TIMER, WM_DESTROY = 0x00FF, 0x0113, 0x0002
RID_INPUT, RIM_TYPEMOUSE, RIDEV_INPUTSINK = 0x10000003, 0, 0x00000100
HWND_MESSAGE = wt.HWND(-3)

freq = ctypes.c_int64()
kernel32.QueryPerformanceFrequency(ctypes.byref(freq))


def qpc_us():
    c = ctypes.c_int64()
    kernel32.QueryPerformanceCounter(ctypes.byref(c))
    return c.value * 1000000 // freq.value


def main():
    if len(sys.argv) not in (2, 3):
        print('usage: input_log.py <out folder> [seconds]')
        sys.exit(2)
    out = sys.argv[1]
    seconds = float(sys.argv[2]) if len(sys.argv) == 3 else 1800.0
    os.makedirs(out, exist_ok=True)
    mouse = open(os.path.join(out, 'mouse.csv'), 'w', newline='\n')
    pad = open(os.path.join(out, 'pad.csv'), 'w', newline='\n')
    mouse.write('qpc_us,device,flags,dx,dy,button_flags,button_data\n')
    pad.write('qpc_us,pad,packet,buttons,lt,rt,lx,ly,rx,ry\n')
    with open(os.path.join(out, 'info.txt'), 'w', newline='\n') as f:
        f.write('input_log.py (README.md stage A)\nstart (local): %s\nqpc_frequency: %d\n'
                'qpc_us at start: %d\nseconds: %g\npid: %d\n' % (
                    time.strftime('%Y-%m-%d %H:%M:%S'), freq.value, qpc_us(), seconds, os.getpid()))
    deadline = time.monotonic() + seconds
    stop = threading.Event()
    counts = [0, 0]

    def pads():
        try:
            xinput = ctypes.WinDLL('xinput1_4')
        except OSError:
            return
        state = XINPUT_STATE()
        last = {}
        connected = []
        scan_at = 0.0
        while not stop.is_set():
            now = time.monotonic()
            if now >= scan_at:        # a pad that is not there is slow to ask: look for new ones every 2 s only
                connected = [i for i in range(4) if xinput.XInputGetState(i, ctypes.byref(state)) == 0]
                scan_at = now + 2.0
            for i in connected:
                if xinput.XInputGetState(i, ctypes.byref(state)) != 0:
                    continue
                if last.get(i) != state.dwPacketNumber:
                    last[i] = state.dwPacketNumber
                    g = state.Gamepad
                    pad.write('%d,%d,%d,%d,%d,%d,%d,%d,%d,%d\n' % (qpc_us(), i, state.dwPacketNumber, g.wButtons,
                              g.bLeftTrigger, g.bRightTrigger, g.sThumbLX, g.sThumbLY, g.sThumbRX, g.sThumbRY))
                    counts[1] += 1
            time.sleep(0.004)

    raw = RAWINPUT()

    def proc(hwnd, msg, wparam, lparam):
        if msg == WM_INPUT:
            size = wt.UINT(ctypes.sizeof(raw))
            got = user32.GetRawInputData(lparam, RID_INPUT, ctypes.byref(raw), ctypes.byref(size), ctypes.sizeof(RAWINPUTHEADER))
            if got != 0xFFFFFFFF and raw.header.dwType == RIM_TYPEMOUSE:
                m = raw.mouse
                mouse.write('%d,%d,%d,%d,%d,%d,%d\n' % (qpc_us(), raw.header.hDevice or 0, m.usFlags, m.lLastX, m.lLastY,
                                                        m.usButtonFlags, ctypes.c_short(m.usButtonData).value))
                counts[0] += 1
        elif msg == WM_TIMER:
            mouse.flush()
            pad.flush()
            if time.monotonic() >= deadline:
                user32.PostQuitMessage(0)
            return 0
        elif msg == WM_DESTROY:
            user32.PostQuitMessage(0)
            return 0
        return user32.DefWindowProcW(hwnd, msg, wparam, lparam)

    wndproc = WNDPROC(proc)
    cls = WNDCLASSW()
    cls.lpfnWndProc = wndproc
    cls.hInstance = kernel32.GetModuleHandleW(None)
    cls.lpszClassName = 'FwInputLog'
    if not user32.RegisterClassW(ctypes.byref(cls)):
        print('STOP: RegisterClassW failed (%d)' % ctypes.get_last_error())
        sys.exit(1)
    hwnd = user32.CreateWindowExW(0, cls.lpszClassName, 'FwInputLog', 0, 0, 0, 0, 0, HWND_MESSAGE, None, cls.hInstance, None)
    if not hwnd:
        print('STOP: CreateWindowExW failed (%d)' % ctypes.get_last_error())
        sys.exit(1)
    rid = RAWINPUTDEVICE(1, 2, RIDEV_INPUTSINK, hwnd)       # generic desktop / mouse
    if not user32.RegisterRawInputDevices(ctypes.byref(rid), 1, ctypes.sizeof(rid)):
        print('STOP: RegisterRawInputDevices failed (%d)' % ctypes.get_last_error())
        sys.exit(1)
    user32.SetTimer(hwnd, 1, 1000, None)
    thread = threading.Thread(target=pads, daemon=True)
    thread.start()
    print('input_log: logging to %s for %g s (pid %d)' % (out, seconds, os.getpid()), flush=True)
    msg = wt.MSG()
    while user32.GetMessageW(ctypes.byref(msg), None, 0, 0) > 0:
        user32.DispatchMessageW(ctypes.byref(msg))
    stop.set()
    thread.join(1.0)
    mouse.close()
    pad.close()
    print('input_log: done, %d mouse rows, %d pad rows' % (counts[0], counts[1]))


main()
