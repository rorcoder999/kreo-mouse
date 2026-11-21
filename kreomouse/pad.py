"""Controller input backends.

* XInputPad - controller in X mode (shows up as "Xbox 360 Controller"). Sticks, triggers, buttons, Guide.
* HidPad    - controller in D / PlayStation mode (DS4- or DualSense-style HID). Adds the trackpad.

Both fill the same PadState so the engine doesn't care which mode the controller is in.
"""
import ctypes
import threading
import time
from ctypes import wintypes
from dataclasses import dataclass, field

BUTTONS = ["a", "b", "x", "y", "lb", "rb", "back", "start", "guide", "l3", "r3",
           "dpad_up", "dpad_down", "dpad_left", "dpad_right", "pad_click"]


@dataclass
class Touch:
    id: int
    x: float  # 0..1 left->right
    y: float  # 0..1 top->bottom


@dataclass
class PadState:
    connected: bool = False
    backend: str = "none"
    name: str = ""
    lx: float = 0.0  # -1..1, right positive
    ly: float = 0.0  # -1..1, UP positive
    rx: float = 0.0
    ry: float = 0.0
    lt: float = 0.0  # 0..1
    rt: float = 0.0
    buttons: set = field(default_factory=set)
    touches: list = field(default_factory=list)
    has_touchpad: bool = False
    touch_aspect: float = 1920 / 942
    raw: bytes = b""


# =================================================================== XInput
class _XGamepad(ctypes.Structure):
    _fields_ = [("wButtons", wintypes.WORD), ("bLeftTrigger", ctypes.c_ubyte),
                ("bRightTrigger", ctypes.c_ubyte), ("sThumbLX", ctypes.c_short),
                ("sThumbLY", ctypes.c_short), ("sThumbRX", ctypes.c_short), ("sThumbRY", ctypes.c_short)]


class _XState(ctypes.Structure):
    _fields_ = [("dwPacketNumber", wintypes.DWORD), ("Gamepad", _XGamepad)]


class _XVibration(ctypes.Structure):
    _fields_ = [("wLeftMotorSpeed", wintypes.WORD), ("wRightMotorSpeed", wintypes.WORD)]


_XBITS = {
    0x0001: "dpad_up", 0x0002: "dpad_down", 0x0004: "dpad_left", 0x0008: "dpad_right",
    0x0010: "start", 0x0020: "back", 0x0040: "l3", 0x0080: "r3",
    0x0100: "lb", 0x0200: "rb", 0x0400: "guide",
    0x1000: "a", 0x2000: "b", 0x4000: "x", 0x8000: "y",
}


class XInputPad:
    def __init__(self):
        self.dll = None
        for name in ("xinput1_4", "xinput1_3", "xinput9_1_0"):
            try:
                self.dll = ctypes.WinDLL(name)
                break
            except OSError:
                continue
        self.get_state = None
        if self.dll is not None:
            try:  # undocumented XInputGetStateEx (ordinal 100) also reports the Guide button
                self.get_state = self.dll[100]
            except (AttributeError, OSError):
                self.get_state = self.dll.XInputGetState
            self.get_state.argtypes = [wintypes.DWORD, ctypes.POINTER(_XState)]
            self.get_state.restype = wintypes.DWORD
        self.slot = None
        self._next_scan = 0.0

    def _scan(self):
        st = _XState()
        for i in range(4):
            if self.get_state(i, ctypes.byref(st)) == 0:
                return i
        return None

    def read(self, out: PadState) -> bool:
        if self.get_state is None:
            return False
        now = time.monotonic()
        if self.slot is None:
            if now < self._next_scan:
                return False
            self._next_scan = now + 1.0  # scanning empty slots is slow, so do it at most once a second
            self.slot = self._scan()
            if self.slot is None:
                return False
        st = _XState()
        if self.get_state(self.slot, ctypes.byref(st)) != 0:
            self.slot = None
            return False
        g = st.Gamepad
        out.connected = True
        out.backend = "xinput"
        out.name = f"X mode (XInput slot {self.slot})"
        out.lx, out.ly = g.sThumbLX / 32767.0, g.sThumbLY / 32767.0
        out.rx, out.ry = g.sThumbRX / 32767.0, g.sThumbRY / 32767.0
        out.lt, out.rt = g.bLeftTrigger / 255.0, g.bRightTrigger / 255.0
        out.buttons = {n for bit, n in _XBITS.items() if g.wButtons & bit}
        out.touches = []
        out.has_touchpad = False
        out.raw = bytes(st)
        return True

    def rumble(self, strength=0.5, ms=80):
        if self.dll is None or self.slot is None:
            return
        slot = self.slot

        def run():
            v = int(65535 * strength)
            try:
                self.dll.XInputSetState(slot, ctypes.byref(_XVibration(v, v)))
                time.sleep(ms / 1000)
                self.dll.XInputSetState(slot, ctypes.byref(_XVibration(0, 0)))
            except Exception:
                pass
        threading.Thread(target=run, daemon=True).start()


# =================================================================== raw HID
_setupapi = ctypes.WinDLL("setupapi", use_last_error=True)
_hid = ctypes.WinDLL("hid", use_last_error=True)
_k32 = ctypes.WinDLL("kernel32", use_last_error=True)


class _GUID(ctypes.Structure):
    _fields_ = [("Data1", wintypes.DWORD), ("Data2", wintypes.WORD), ("Data3", wintypes.WORD),
                ("Data4", ctypes.c_ubyte * 8)]


class _SP_DEVICE_INTERFACE_DATA(ctypes.Structure):
    _fields_ = [("cbSize", wintypes.DWORD), ("InterfaceClassGuid", _GUID),
                ("Flags", wintypes.DWORD), ("Reserved", ctypes.c_size_t)]


class _HIDD_ATTRIBUTES(ctypes.Structure):
    _fields_ = [("Size", wintypes.ULONG), ("VendorID", wintypes.USHORT),
                ("ProductID", wintypes.USHORT), ("VersionNumber", wintypes.USHORT)]


class _HIDP_CAPS(ctypes.Structure):
    _fields_ = [("Usage", wintypes.USHORT), ("UsagePage", wintypes.USHORT),
                ("InputReportByteLength", wintypes.USHORT), ("OutputReportByteLength", wintypes.USHORT),
                ("FeatureReportByteLength", wintypes.USHORT), ("Reserved", wintypes.USHORT * 17),
                ("Fields", wintypes.USHORT * 10)]


class _OVERLAPPED(ctypes.Structure):
    _fields_ = [("Internal", ctypes.c_size_t), ("InternalHigh", ctypes.c_size_t),
                ("Offset", wintypes.DWORD), ("OffsetHigh", wintypes.DWORD), ("hEvent", wintypes.HANDLE)]


_setupapi.SetupDiGetClassDevsW.restype = wintypes.HANDLE
_setupapi.SetupDiGetClassDevsW.argtypes = [ctypes.POINTER(_GUID), wintypes.LPCWSTR, wintypes.HWND, wintypes.DWORD]
_setupapi.SetupDiEnumDeviceInterfaces.argtypes = [wintypes.HANDLE, ctypes.c_void_p, ctypes.POINTER(_GUID),
                                                  wintypes.DWORD, ctypes.POINTER(_SP_DEVICE_INTERFACE_DATA)]
_setupapi.SetupDiGetDeviceInterfaceDetailW.argtypes = [wintypes.HANDLE, ctypes.POINTER(_SP_DEVICE_INTERFACE_DATA),
                                                       ctypes.c_void_p, wintypes.DWORD,
                                                       ctypes.POINTER(wintypes.DWORD), ctypes.c_void_p]
_setupapi.SetupDiDestroyDeviceInfoList.argtypes = [wintypes.HANDLE]
_k32.CreateFileW.restype = wintypes.HANDLE
_k32.CreateFileW.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, ctypes.c_void_p,
                             wintypes.DWORD, wintypes.DWORD, wintypes.HANDLE]
_k32.ReadFile.argtypes = [wintypes.HANDLE, ctypes.c_void_p, wintypes.DWORD,
                          ctypes.POINTER(wintypes.DWORD), ctypes.POINTER(_OVERLAPPED)]
_k32.GetOverlappedResult.argtypes = [wintypes.HANDLE, ctypes.POINTER(_OVERLAPPED),
                                     ctypes.POINTER(wintypes.DWORD), wintypes.BOOL]
_k32.CreateEventW.restype = wintypes.HANDLE
_k32.CreateEventW.argtypes = [ctypes.c_void_p, wintypes.BOOL, wintypes.BOOL, wintypes.LPCWSTR]
_k32.WaitForSingleObject.argtypes = [wintypes.HANDLE, wintypes.DWORD]
_k32.CancelIo.argtypes = [wintypes.HANDLE]
_k32.CloseHandle.argtypes = [wintypes.HANDLE]
_k32.ResetEvent.argtypes = [wintypes.HANDLE]
_hid.HidD_GetAttributes.argtypes = [wintypes.HANDLE, ctypes.POINTER(_HIDD_ATTRIBUTES)]
_hid.HidD_GetPreparsedData.argtypes = [wintypes.HANDLE, ctypes.POINTER(ctypes.c_void_p)]
_hid.HidD_FreePreparsedData.argtypes = [ctypes.c_void_p]
_hid.HidP_GetCaps.argtypes = [ctypes.c_void_p, ctypes.POINTER(_HIDP_CAPS)]
_hid.HidD_GetProductString.argtypes = [wintypes.HANDLE, ctypes.c_void_p, wintypes.ULONG]
_hid.HidD_GetFeature.argtypes = [wintypes.HANDLE, ctypes.c_void_p, wintypes.ULONG]

INVALID_HANDLE = wintypes.HANDLE(-1).value
GENERIC_READ, GENERIC_WRITE = 0x80000000, 0x40000000
FILE_SHARE_RW = 0x3
OPEN_EXISTING = 3
FILE_FLAG_OVERLAPPED = 0x40000000
ERROR_IO_PENDING = 997
WAIT_OBJECT_0, WAIT_TIMEOUT = 0, 0x102

SONY = 0x054C
DS4_PIDS = {0x05C4, 0x09CC, 0x0BA0}
DUALSENSE_PIDS = {0x0CE6, 0x0DF2}


@dataclass
class HidInfo:
    path: str
    vid: int
    pid: int
    usage_page: int
    usage: int
    in_len: int
    product: str


def list_hid_gamepads():
    """All HID game controllers (usage Joystick/Gamepad), skipping the XInput HID shadow devices."""
    guid = _GUID()
    _hid.HidD_GetHidGuid(ctypes.byref(guid))
    hdev = _setupapi.SetupDiGetClassDevsW(ctypes.byref(guid), None, None, 0x12)  # PRESENT|DEVICEINTERFACE
    found = []
    if hdev == INVALID_HANDLE:
        return found
    try:
        idx = 0
        while True:
            ifd = _SP_DEVICE_INTERFACE_DATA(cbSize=ctypes.sizeof(_SP_DEVICE_INTERFACE_DATA))
            if not _setupapi.SetupDiEnumDeviceInterfaces(hdev, None, ctypes.byref(guid), idx, ctypes.byref(ifd)):
                break
            idx += 1
            need = wintypes.DWORD()
            _setupapi.SetupDiGetDeviceInterfaceDetailW(hdev, ctypes.byref(ifd), None, 0, ctypes.byref(need), None)
            buf = ctypes.create_string_buffer(need.value)
            ctypes.cast(buf, ctypes.POINTER(wintypes.DWORD))[0] = 8 if ctypes.sizeof(ctypes.c_void_p) == 8 else 6
            if not _setupapi.SetupDiGetDeviceInterfaceDetailW(hdev, ctypes.byref(ifd), buf, need, None, None):
                continue
            path = ctypes.wstring_at(ctypes.addressof(buf) + 4)
            if "ig_" in path.lower():  # XInput devices: read those through XInput instead
                continue
            h = _k32.CreateFileW(path, 0, FILE_SHARE_RW, None, OPEN_EXISTING, 0, None)
            if h == INVALID_HANDLE or h is None:
                continue
            try:
                attr = _HIDD_ATTRIBUTES(Size=ctypes.sizeof(_HIDD_ATTRIBUTES))
                if not _hid.HidD_GetAttributes(h, ctypes.byref(attr)):
                    continue
                pp = ctypes.c_void_p()
                if not _hid.HidD_GetPreparsedData(h, ctypes.byref(pp)):
                    continue
                caps = _HIDP_CAPS()
                _hid.HidP_GetCaps(pp, ctypes.byref(caps))
                _hid.HidD_FreePreparsedData(pp)
                if caps.UsagePage != 0x01 or caps.Usage not in (0x04, 0x05):
                    continue
                name = ctypes.create_unicode_buffer(128)
                _hid.HidD_GetProductString(h, name, ctypes.sizeof(name))
                found.append(HidInfo(path, attr.VendorID, attr.ProductID, caps.UsagePage, caps.Usage,
                                     caps.InputReportByteLength, name.value or "HID gamepad"))
            finally:
                _k32.CloseHandle(h)
    finally:
        _setupapi.SetupDiDestroyDeviceInfoList(hdev)
    return found


_HAT = {0: ("dpad_up",), 1: ("dpad_up", "dpad_right"), 2: ("dpad_right",), 3: ("dpad_down", "dpad_right"),
        4: ("dpad_down",), 5: ("dpad_down", "dpad_left"), 6: ("dpad_left",), 7: ("dpad_up", "dpad_left")}


def _axis(v):
    return max(-1.0, min(1.0, (v - 128) / 127.0))


def _touch(b, i, w, h):
    """4-byte touch record at b[i]: [active/id][x lo][x hi | y lo][y hi]."""
    if i + 3 >= len(b) or b[i] & 0x80:
        return None
    x = b[i + 1] | ((b[i + 2] & 0x0F) << 8)
    y = (b[i + 2] >> 4) | (b[i + 3] << 4)
    return Touch(b[i] & 0x7F, min(1.0, x / w), min(1.0, y / h))


def parse_ds4(b: bytes, out: PadState):
    rid = b[0]
    if rid == 0x11 and len(b) >= 78:
        d = b[3:]
    elif rid == 0x01:
        d = b[1:]
    else:
        return False
    out.lx, out.ly, out.rx, out.ry = _axis(d[0]), -_axis(d[1]), _axis(d[2]), -_axis(d[3])
    btn = set(_HAT.get(d[4] & 0x0F, ()))
    for bit, n in ((0x10, "x"), (0x20, "a"), (0x40, "b"), (0x80, "y")):
        if d[4] & bit:
            btn.add(n)
    for bit, n in ((0x01, "lb"), (0x02, "rb"), (0x10, "back"), (0x20, "start"), (0x40, "l3"), (0x80, "r3")):
        if d[5] & bit:
            btn.add(n)
    if d[6] & 0x01:
        btn.add("guide")
    if d[6] & 0x02:
        btn.add("pad_click")
    out.buttons = btn
    if len(d) > 8:
        out.lt, out.rt = d[7] / 255.0, d[8] / 255.0
    else:  # short Bluetooth report: digital triggers only
        out.lt, out.rt = (1.0 if d[5] & 0x04 else 0.0), (1.0 if d[5] & 0x08 else 0.0)
    if len(d) >= 42:
        out.has_touchpad = True
        out.touch_aspect = 1920 / 942
        out.touches = [t for t in (_touch(d, 34, 1920, 942), _touch(d, 38, 1920, 942)) if t]
    else:
        out.touches = []
    return True


def parse_dualsense(b: bytes, out: PadState):
    rid = b[0]
    if rid == 0x31 and len(b) >= 64:
        d = b[2:]
    elif rid == 0x01 and len(b) >= 40:
        d = b[1:]
    else:
        return parse_ds4(b, out)  # short BT report uses the DS4 layout
    out.lx, out.ly, out.rx, out.ry = _axis(d[0]), -_axis(d[1]), _axis(d[2]), -_axis(d[3])
    out.lt, out.rt = d[4] / 255.0, d[5] / 255.0
    btn = set(_HAT.get(d[7] & 0x0F, ()))
    for bit, n in ((0x10, "x"), (0x20, "a"), (0x40, "b"), (0x80, "y")):
        if d[7] & bit:
            btn.add(n)
    for bit, n in ((0x01, "lb"), (0x02, "rb"), (0x10, "back"), (0x20, "start"), (0x40, "l3"), (0x80, "r3")):
        if d[8] & bit:
            btn.add(n)
    if d[9] & 0x01:
        btn.add("guide")
    if d[9] & 0x02:
        btn.add("pad_click")
    out.buttons = btn
    out.has_touchpad = True
    out.touch_aspect = 1920 / 1080
    out.touches = [t for t in (_touch(d, 32, 1920, 1080), _touch(d, 36, 1920, 1080)) if t]
    return True


class HidPad:
    """Reads a PlayStation-style controller on a background thread."""

    def __init__(self):
        self.info = None
        self.handle = None
        self.parser = None
        self._lock = threading.Lock()
        self._latest = None
        self._latest_t = 0.0
        self._thread = None
        self._stop = threading.Event()
        self._next_scan = 0.0
        self.override = ""  # "VVVV:PPPP" to force a device

    def _pick(self):
        devs = list_hid_gamepads()
        if self.override:
            try:
                v, p = (int(x, 16) for x in self.override.split(":"))
                devs = [d for d in devs if d.vid == v and d.pid == p] or devs
            except ValueError:
                pass
        for d in devs:
            if d.vid == SONY and d.pid in DUALSENSE_PIDS:
                return d, parse_dualsense
        for d in devs:
            if (d.vid == SONY and d.pid in DS4_PIDS) or d.in_len >= 64:
                return d, parse_ds4  # Sony DS4 or a DS4-compatible clone (64-byte reports)
        return None, None

    def _open(self):
        info, parser = self._pick()
        if not info:
            return False
        h = _k32.CreateFileW(info.path, GENERIC_READ | GENERIC_WRITE, FILE_SHARE_RW, None,
                             OPEN_EXISTING, FILE_FLAG_OVERLAPPED, None)
        if h == INVALID_HANDLE or h is None:
            h = _k32.CreateFileW(info.path, GENERIC_READ, FILE_SHARE_RW, None,
                                 OPEN_EXISTING, FILE_FLAG_OVERLAPPED, None)
        if h == INVALID_HANDLE or h is None:
            return False
        # Over Bluetooth, reading a feature report switches DS4/DualSense to full reports (with touchpad).
        for fid, ln in ((0x02, 37), (0x05, 41)):
            fb = (ctypes.c_ubyte * 64)(fid)
            _hid.HidD_GetFeature(h, fb, ln)
        self.info, self.handle, self.parser = info, h, parser
        self._stop.clear()
        self._thread = threading.Thread(target=self._reader, daemon=True)
        self._thread.start()
        return True

    def _reader(self):
        n = max(self.info.in_len, 64)
        buf = (ctypes.c_ubyte * n)()
        ev = _k32.CreateEventW(None, True, False, None)
        try:
            while not self._stop.is_set():
                ov = _OVERLAPPED(hEvent=ev)
                _k32.ResetEvent(ev)
                got = wintypes.DWORD()
                ok = _k32.ReadFile(self.handle, buf, n, ctypes.byref(got), ctypes.byref(ov))
                if not ok:
                    if ctypes.get_last_error() != ERROR_IO_PENDING:
                        break
                    while True:
                        r = _k32.WaitForSingleObject(ev, 200)
                        if r == WAIT_OBJECT_0 or self._stop.is_set():
                            break
                    if self._stop.is_set():
                        _k32.CancelIo(self.handle)
                        _k32.GetOverlappedResult(self.handle, ctypes.byref(ov), ctypes.byref(got), True)
                        break
                    if not _k32.GetOverlappedResult(self.handle, ctypes.byref(ov), ctypes.byref(got), False):
                        break
                data = bytes(buf[:got.value])
                with self._lock:
                    self._latest = data
                    self._latest_t = time.monotonic()
        finally:
            _k32.CloseHandle(ev)
            self._stop.set()

    def close(self):
        self._stop.set()
        if self._thread:
            self._thread.join(timeout=1)
        if self.handle:
            _k32.CloseHandle(self.handle)
        self.handle = None
        self.info = None
        self._thread = None
        self._latest = None

    def read(self, out: PadState) -> bool:
        if self.handle is None:
            now = time.monotonic()
            if now < self._next_scan:
                return False
            self._next_scan = now + 2.0
            if not self._open():
                return False
        if self._stop.is_set():  # reader died: device unplugged
            self.close()
            return False
        with self._lock:
            data = self._latest
        if not data:
            return False
        if not self.parser(data, out):
            return False
        out.connected = True
        out.backend = "hid"
        out.name = f"D mode: {self.info.product} ({self.info.vid:04X}:{self.info.pid:04X})"
        out.raw = data
        return True


class PadManager:
    """Prefers the HID (trackpad-capable) controller, falls back to XInput."""

    def __init__(self):
        self.hid = HidPad()
        self.xinput = XInputPad()
        self.state = PadState()

    def poll(self) -> PadState:
        s = PadState()
        if not self.hid.read(s):
            s = PadState()
            if not self.xinput.read(s):
                s = PadState()
        self.state = s
        return s

    def rumble(self, strength=0.5, ms=80):
        if self.state.backend == "xinput":
            self.xinput.rumble(strength, ms)

    def close(self):
        self.hid.close()
