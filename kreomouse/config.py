"""Settings: defaults, load/save to %APPDATA%\\KreoMouse\\config.json."""
import copy
import json
import os
import threading

APP_DIR = os.path.join(os.environ.get("APPDATA", os.path.expanduser("~")), "KreoMouse")
CONFIG_PATH = os.path.join(APP_DIR, "config.json")

DEFAULTS = {
    "enabled": True,
    "sensitivity": 1.0,          # global speed multiplier (D-pad up/down steps it)
    "poll_hz": 250,
    "move_method": "relative",   # "relative" (SendInput) or "exact" (ignores Windows pointer acceleration)
    "left_stick": "cursor",      # cursor | scroll | none
    "right_stick": "scroll",
    "stick_style": "joystick",   # joystick (speed) | trackpad (stick swipes like a finger on a pad)
    "stick": {
        "deadzone": 0.08,
        "outer_deadzone": 0.95,
        "curve": 2.0,
        "max_speed": 1500,       # px/s at full tilt
        "accel_delay_ms": 250,
        "accel_ramp_ms": 400,
        "accel_boost": 2.0,
        "smoothing": 0.0,        # 0..1
        "invert_x": False,
        "invert_y": False,
    },
    "stick_trackpad": {
        "range_px": 450,         # cursor travel for a centre-to-edge swipe
        "edge_glide": True,      # keep moving while the stick is held at the rim
        "edge_speed": 900,       # px/s
    },
    "precision_factor": 0.3,
    "scroll": {
        "deadzone": 0.15,
        "speed": 14,             # notches/s at full tilt
        "curve": 2.0,
        "smooth": True,
        "invert": False,
        "horizontal": True,
    },
    "trackpad": {
        "enabled": True,
        "sensitivity": 1.0,
        "accel": 0.6,
        "tap_to_click": True,
        "tap_ms": 180,
        "tap_move": 0.025,
        "two_finger_scroll": True,
        "scroll_speed": 1.0,
        "natural_scroll": True,
        "right_click_zone": True,   # pressing the pad on its right half = right click
        "edge_scroll": True,        # one finger on the right edge scrolls (for single-touch pads)
        "edge_scroll_horizontal": False,  # one finger on the bottom edge scrolls sideways
        "edge_width": 0.12,         # fraction of the pad width that counts as the edge
        "edge_scroll_speed": 1.0,
        "edge_scroll_invert": False,
    },
    "triggers": {"press": 0.30, "release": 0.20},
    "buttons": {
        "lt": "click_left",
        "rt": "click_right",
        "lb": "key:ctrl",
        "rb": "key:shift",
        "a": "click_left",
        "b": "click_right",
        "x": "click_middle",
        "y": "precision",
        "l3": "stick_style_toggle",
        "r3": "key:alt",
        "dpad_up": "sens_up",
        "dpad_down": "sens_down",
        "dpad_left": "key:browser_back",
        "dpad_right": "key:browser_forward",
        "back": "osk",
        "start": "key:win",
        "guide": "toggle_mouse",
        "pad_click": "click_auto",
    },
    "toggle_combo_ms": 1000,     # hold Back + Start this long to turn mouse mode on/off
    "rumble": True,
    "show_toasts": True,
    "run_at_startup": False,
    "hid_override": "",          # "VVVV:PPPP" to force a specific D-mode device
}

BUTTON_LABELS = {
    "lt": "LT (left trigger)", "rt": "RT (right trigger)", "lb": "LB", "rb": "RB",
    "a": "A / Cross", "b": "B / Circle", "x": "X / Square", "y": "Y / Triangle",
    "l3": "L3 (left stick press)", "r3": "R3 (right stick press)",
    "dpad_up": "D-pad up", "dpad_down": "D-pad down", "dpad_left": "D-pad left", "dpad_right": "D-pad right",
    "back": "Back / View / Share", "start": "Start / Menu / Options", "guide": "Home / Guide / PS",
    "pad_click": "Trackpad press",
}

ACTIONS = [
    ("none", "Nothing"),
    ("click_left", "Left click"),
    ("click_right", "Right click"),
    ("click_middle", "Middle click"),
    ("click_x1", "Mouse back (X1)"),
    ("click_x2", "Mouse forward (X2)"),
    ("click_auto", "Left/right click by pad side"),
    ("key:ctrl", "Ctrl (hold)"),
    ("key:shift", "Shift (hold)"),
    ("key:alt", "Alt (hold)"),
    ("key:win", "Windows key"),
    ("key:ctrl+shift", "Ctrl + Shift (hold)"),
    ("key:enter", "Enter"),
    ("key:esc", "Esc"),
    ("key:tab", "Tab"),
    ("key:space", "Space"),
    ("key:backspace", "Backspace"),
    ("key:delete", "Delete"),
    ("key:ctrl+c", "Copy (Ctrl+C)"),
    ("key:ctrl+v", "Paste (Ctrl+V)"),
    ("key:ctrl+z", "Undo (Ctrl+Z)"),
    ("key:alt+tab", "Alt+Tab (hold to pick)"),
    ("key:win+d", "Show desktop (Win+D)"),
    ("key:up", "Arrow up"),
    ("key:down", "Arrow down"),
    ("key:left", "Arrow left"),
    ("key:right", "Arrow right"),
    ("key:pageup", "Page up"),
    ("key:pagedown", "Page down"),
    ("key:browser_back", "Browser back"),
    ("key:browser_forward", "Browser forward"),
    ("key:volume_up", "Volume up"),
    ("key:volume_down", "Volume down"),
    ("key:volume_mute", "Mute"),
    ("key:media_play", "Play / pause"),
    ("precision", "Precision mode (hold)"),
    ("precision_toggle", "Precision mode (toggle)"),
    ("sens_up", "Sensitivity up"),
    ("sens_down", "Sensitivity down"),
    ("stick_style_toggle", "Switch stick: joystick / trackpad"),
    ("osk", "On-screen keyboard"),
    ("toggle_mouse", "Mouse mode on/off"),
]

SENS_STEPS = [0.25, 0.35, 0.5, 0.7, 0.85, 1.0, 1.2, 1.4, 1.7, 2.0, 2.5, 3.0, 4.0]


def _merge(base, over):
    out = copy.deepcopy(base)
    for k, v in (over or {}).items():
        if k in out and isinstance(out[k], dict) and isinstance(v, dict):
            out[k] = _merge(out[k], v)
        elif k in out:
            out[k] = v
    return out


class Config:
    def __init__(self, path=CONFIG_PATH):
        self.path = path
        self.data = copy.deepcopy(DEFAULTS)
        self._timer = None
        self._lock = threading.Lock()
        self.load()

    def load(self):
        try:
            with open(self.path, "r", encoding="utf-8") as f:
                self.data = _merge(DEFAULTS, json.load(f))
        except (OSError, ValueError):
            self.data = copy.deepcopy(DEFAULTS)

    def save_now(self):
        with self._lock:
            os.makedirs(os.path.dirname(self.path), exist_ok=True)
            tmp = self.path + ".tmp"
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump(self.data, f, indent=2)
            os.replace(tmp, self.path)

    def save(self, delay=0.5):
        """Debounced save so dragging a slider doesn't hammer the disk."""
        if self._timer:
            self._timer.cancel()
        self._timer = threading.Timer(delay, self.save_now)
        self._timer.daemon = True
        self._timer.start()

    def reset(self):
        self.data = copy.deepcopy(DEFAULTS)
        self.save_now()

    def __getitem__(self, k):
        return self.data[k]

    def __setitem__(self, k, v):
        self.data[k] = v
