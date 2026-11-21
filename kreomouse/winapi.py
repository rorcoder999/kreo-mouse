"""Thin ctypes layer over the Win32 APIs KreoMouse needs: SendInput, cursor, DPI, timers."""
import ctypes
from ctypes import wintypes

user32 = ctypes.WinDLL("user32", use_last_error=True)
kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
winmm = ctypes.WinDLL("winmm")

ULONG_PTR = ctypes.c_size_t

INPUT_MOUSE, INPUT_KEYBOARD = 0, 1
MOUSEEVENTF_MOVE = 0x0001
MOUSEEVENTF_LEFTDOWN, MOUSEEVENTF_LEFTUP = 0x0002, 0x0004
MOUSEEVENTF_RIGHTDOWN, MOUSEEVENTF_RIGHTUP = 0x0008, 0x0010
MOUSEEVENTF_MIDDLEDOWN, MOUSEEVENTF_MIDDLEUP = 0x0020, 0x0040
MOUSEEVENTF_XDOWN, MOUSEEVENTF_XUP = 0x0080, 0x0100
MOUSEEVENTF_WHEEL, MOUSEEVENTF_HWHEEL = 0x0800, 0x1000
KEYEVENTF_EXTENDEDKEY, KEYEVENTF_KEYUP = 0x0001, 0x0002
MAPVK_VK_TO_VSC = 0


class MOUSEINPUT(ctypes.Structure):
    _fields_ = [("dx", wintypes.LONG), ("dy", wintypes.LONG), ("mouseData", wintypes.DWORD),
                ("dwFlags", wintypes.DWORD), ("time", wintypes.DWORD), ("dwExtraInfo", ULONG_PTR)]


class KEYBDINPUT(ctypes.Structure):
    _fields_ = [("wVk", wintypes.WORD), ("wScan", wintypes.WORD), ("dwFlags", wintypes.DWORD),
                ("time", wintypes.DWORD), ("dwExtraInfo", ULONG_PTR)]


class HARDWAREINPUT(ctypes.Structure):
    _fields_ = [("uMsg", wintypes.DWORD), ("wParamL", wintypes.WORD), ("wParamH", wintypes.WORD)]


class _INPUTUNION(ctypes.Union):
    _fields_ = [("mi", MOUSEINPUT), ("ki", KEYBDINPUT), ("hi", HARDWAREINPUT)]


class INPUT(ctypes.Structure):
    _fields_ = [("type", wintypes.DWORD), ("u", _INPUTUNION)]


user32.SendInput.argtypes = [wintypes.UINT, ctypes.POINTER(INPUT), ctypes.c_int]
user32.SendInput.restype = wintypes.UINT
user32.MapVirtualKeyW.argtypes = [wintypes.UINT, wintypes.UINT]
user32.MapVirtualKeyW.restype = wintypes.UINT

# Marker so we could recognise our own injected events if ever needed.
KREO_TAG = 0x4B52454F


def _send(*inputs):
    arr = (INPUT * len(inputs))(*inputs)
    user32.SendInput(len(inputs), arr, ctypes.sizeof(INPUT))


def _mouse(flags, dx=0, dy=0, data=0):
    i = INPUT(type=INPUT_MOUSE)
    i.u.mi = MOUSEINPUT(dx, dy, ctypes.c_uint32(data).value, flags, 0, KREO_TAG)
    return i


# ---------------------------------------------------------------- mouse
def move_relative(dx: int, dy: int):
    if dx or dy:
        _send(_mouse(MOUSEEVENTF_MOVE, dx, dy))


class POINT(ctypes.Structure):
    _fields_ = [("x", wintypes.LONG), ("y", wintypes.LONG)]


def move_exact(dx: int, dy: int):
    """Move by exactly dx,dy pixels, ignoring Windows pointer speed/acceleration."""
    if not (dx or dy):
        return
    p = POINT()
    user32.GetCursorPos(ctypes.byref(p))
    user32.SetCursorPos(p.x + dx, p.y + dy)


_BTN = {
    "left": (MOUSEEVENTF_LEFTDOWN, MOUSEEVENTF_LEFTUP, 0),
    "right": (MOUSEEVENTF_RIGHTDOWN, MOUSEEVENTF_RIGHTUP, 0),
    "middle": (MOUSEEVENTF_MIDDLEDOWN, MOUSEEVENTF_MIDDLEUP, 0),
    "x1": (MOUSEEVENTF_XDOWN, MOUSEEVENTF_XUP, 1),
    "x2": (MOUSEEVENTF_XDOWN, MOUSEEVENTF_XUP, 2),
}


def mouse_button(name: str, down: bool):
    d, u, data = _BTN[name]
    _send(_mouse(d if down else u, data=data))


def wheel(units: int, horizontal=False):
    """units: 120 = one notch. Positive = up / right."""
    if units:
        _send(_mouse(MOUSEEVENTF_HWHEEL if horizontal else MOUSEEVENTF_WHEEL, data=units))


# ---------------------------------------------------------------- keyboard
VK = {
    "ctrl": 0xA2, "shift": 0xA0, "alt": 0xA4, "win": 0x5B,
    "rctrl": 0xA3, "rshift": 0xA1, "ralt": 0xA5,
    "enter": 0x0D, "esc": 0x1B, "tab": 0x09, "space": 0x20, "backspace": 0x08, "delete": 0x2E,
    "up": 0x26, "down": 0x28, "left": 0x25, "right": 0x27,
    "home": 0x24, "end": 0x23, "pageup": 0x21, "pagedown": 0x22,
    "browser_back": 0xA6, "browser_forward": 0xA7,
    "volume_up": 0xAF, "volume_down": 0xAE, "volume_mute": 0xAD,
    "media_play": 0xB3, "media_next": 0xB0, "media_prev": 0xB1,
    "f5": 0x74, "f11": 0x7A, "printscreen": 0x2C, "apps": 0x5D,
}
_EXTENDED = {0xA3, 0xA5, 0x5B, 0x2E, 0x26, 0x28, 0x25, 0x27, 0x24, 0x23, 0x21, 0x22,
             0xA6, 0xA7, 0xAF, 0xAE, 0xAD, 0xB3, 0xB0, 0xB1, 0x2C, 0x5D}


def key(vk: int, down: bool):
    flags = 0 if down else KEYEVENTF_KEYUP
    if vk in _EXTENDED:
        flags |= KEYEVENTF_EXTENDEDKEY
    scan = user32.MapVirtualKeyW(vk, MAPVK_VK_TO_VSC)
    i = INPUT(type=INPUT_KEYBOARD)
    i.u.ki = KEYBDINPUT(vk, scan, flags, 0, KREO_TAG)
    _send(i)


# ---------------------------------------------------------------- misc
def set_dpi_aware():
    try:
        ctypes.windll.shcore.SetProcessDpiAwareness(2)
    except Exception:
        try:
            user32.SetProcessDPIAware()
        except Exception:
            pass


def high_res_timer(on: bool):
    (winmm.timeBeginPeriod if on else winmm.timeEndPeriod)(1)


def single_instance(name="KreoMouse.SingleInstance"):
    """Returns a handle if we are the first instance, else None."""
    kernel32.CreateMutexW.restype = wintypes.HANDLE
    h = kernel32.CreateMutexW(None, False, name)
    if ctypes.get_last_error() == 183:  # ERROR_ALREADY_EXISTS
        return None
    return h


user32.FindWindowW.restype = wintypes.HWND
user32.FindWindowW.argtypes = [wintypes.LPCWSTR, wintypes.LPCWSTR]
user32.PostMessageW.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]


def toggle_osk():
    """Open the Windows on-screen keyboard, or close it if it is already open."""
    hwnd = user32.FindWindowW("OSKMainClass", None)
    if hwnd:
        user32.PostMessageW(hwnd, 0x0010, 0, 0)  # WM_CLOSE
        return
    import os
    shell32 = ctypes.windll.shell32
    # osk.exe lives in System32; a 32/64-bit mismatch would hit WOW64 redirection, so use ShellExecute.
    path = os.path.join(os.environ.get("SystemRoot", r"C:\Windows"), "System32", "osk.exe")
    shell32.ShellExecuteW(None, "open", path, None, None, 1)
